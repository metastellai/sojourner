// Read-only generic CDR subscriber. No publishers, clients or robot configuration.
#include <rclcpp/rclcpp.hpp>
#include <rclcpp/generic_subscription.hpp>
#include <rclcpp/typesupport_helpers.hpp>
#include <nlohmann/json.hpp>
#include <atomic>
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <mutex>
#include <sstream>
#include <thread>
#include <unistd.h>
#include <signal.h>
#include <dlfcn.h>
#include <sys/resource.h>
#include <sched.h>
#include <sys/file.h>
#include <fcntl.h>
#include <cstdlib>
using J=nlohmann::json;
using Clock=std::chrono::steady_clock;
static std::atomic<bool> stopping{false};
static std::mutex output_mutex,queue_mutex;
static std::condition_variable ready;
struct Frame{J meta;std::vector<uint8_t> data;};
static std::deque<Frame> queue;
static size_t pending=0;
static std::map<std::string,uint64_t> sequences,drops,dds_lost;
static bool cameras=false;
static std::atomic<int64_t> last_write_ns{0};
static int stream_lock=-1;
static std::map<std::string,int64_t> memory_kib(const char *path){
 std::ifstream file(path);std::map<std::string,int64_t> out;std::string line,key;int64_t value;
 while(std::getline(file,line)){std::istringstream row(line);if(row>>key>>value)out[key]=value;}
 return out;
}
static void resource_failure(const std::string&reason){
 auto text=J({{"event","native_reader_resource_exit"},{"reason",reason}}).dump()+"\n";
 int flags=fcntl(2,F_GETFL,0);if(flags>=0)fcntl(2,F_SETFL,flags|O_NONBLOCK);
 ssize_t ignored=::write(2,text.data(),text.size());(void)ignored;std::_Exit(75);
}
static J resource_status(){
 auto own=memory_kib("/proc/self/status"),host=memory_kib("/proc/meminfo");
 if(!own.count("VmRSS:")||!host.count("MemAvailable:"))resource_failure("memory_telemetry_missing");
 int64_t used=own["VmRSS:"]+own["VmSwap:"];
 if(used>(cameras?768:384)*1024)resource_failure("resident_plus_swap_budget");
 if(host["MemAvailable:"]<512*1024)resource_failure("host_memory_critical");
 J status={{"resident_plus_swap_kib",used},{"host_available_kib",host["MemAvailable:"]}};
 try {
  J shared;{std::ifstream input("/tmp/cruzr_motion_resources/swap.json");input>>shared;}
  const auto now=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
  const auto age=now-shared.at("monotonic_ns").get<int64_t>();
  if(shared.at("schema")=="cruzr_motion_project_swap_v1"&&age>=0&&age<=15'000'000'000LL)
   status["swap_accounting"]=std::move(shared);
 } catch(const J::exception&) {
  // Missing meter is handled independently by the supervising watchdog.
 }
 return status;
}
static void *zstd_lib=nullptr;
static size_t (*compress_bound)(size_t)=nullptr;
static size_t (*compress_data)(void*,size_t,const void*,size_t,int)=nullptr;
static unsigned (*compression_error)(size_t)=nullptr;
static rclcpp::QoS topic_qos(const std::string &topic){
 if(topic.size()>=5&&topic.compare(topic.size()-5,5,"/info")==0)return rclcpp::QoS(1).reliable().transient_local();
 return rclcpp::QoS(cameras?4:2048).best_effort().durability_volatile();
}
static int64_t wall_ns(){return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::system_clock::now().time_since_epoch()).count();}
static int64_t mono_ns(){return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();}
static void write_all(const void *ptr,size_t size){
 const char *p=static_cast<const char*>(ptr);
 while(size){ssize_t n=::write(1,p,size);if(n<0&&errno==EINTR)continue;if(n<=0){stopping=true;return;}p+=n;size-=n;last_write_ns=mono_ns();}
}
static void emit(J meta,const std::vector<uint8_t>&data={}){
 meta["compressed_bytes"]=data.size();auto header=meta.dump();uint32_t size=header.size();
 std::lock_guard<std::mutex> lock(output_mutex);write_all(&size,4);write_all(header.data(),header.size());
 if(!data.empty())write_all(data.data(),data.size());
}
class TimedSubscription:public rclcpp::GenericSubscription{
 std::string topic,type;
 public:
 TimedSubscription(rclcpp::Node &node,const std::string&t,const std::string&y):
 rclcpp::GenericSubscription(node.get_node_base_interface().get(),rclcpp::get_typesupport_library(y,"rosidl_typesupport_cpp"),t,y,
  topic_qos(t),[](std::shared_ptr<rclcpp::SerializedMessage>){},rclcpp::SubscriptionOptions()),topic(t),type(y){}
 void handle_serialized_message(const std::shared_ptr<rclcpp::SerializedMessage>&msg,const rclcpp::MessageInfo&info)override{
  const auto &raw=msg->get_rcl_serialized_message();const auto &rmw=info.get_rmw_message_info();
  std::ostringstream gid;for(auto b:rmw.publisher_gid.data)gid<<std::hex<<std::setfill('0')<<std::setw(2)<<int(b);
  J meta={{"topic",topic},{"type",type},{"source_receive_wall_ns",wall_ns()},{"source_receive_monotonic_ns",mono_ns()},
   {"dds_source_timestamp_ns",rmw.source_timestamp},{"dds_received_timestamp_ns",rmw.received_timestamp},
   {"publisher_gid",gid.str()},{"raw_bytes",raw.buffer_length},{"codec","raw"}};
  std::lock_guard<std::mutex> lock(queue_mutex);meta["source_sequence"]=++sequences[topic];
  if(queue.size()>=16384||pending+raw.buffer_length>(cameras?384:128)*1024*1024){++drops[topic];return;}
  pending+=raw.buffer_length;queue.push_back({std::move(meta),std::vector<uint8_t>(raw.buffer,raw.buffer+raw.buffer_length)});ready.notify_one();
 }
 void handle_message(std::shared_ptr<void>&message,const rclcpp::MessageInfo&info)override{
  handle_serialized_message(std::static_pointer_cast<rclcpp::SerializedMessage>(message),info);
 }
};
int main(int argc,char **argv){
 try{
  if(argc!=2)throw std::runtime_error("Expected private topic configuration");
  J config;{std::ifstream f(argv[1]);f>>config;}::unlink(argv[1]);
  cameras=config.value("camera_stream",false);
  auto stream=config.value("stream_id",std::string("inspection"));
  if(stream!="commands"&&stream!="telemetry"&&stream!="cameras"&&stream!="inspection")throw std::runtime_error("Unknown reader stream");
  auto lockpath="/tmp/cruzr_native_reader_"+stream+".lock";
  stream_lock=::open(lockpath.c_str(),O_RDWR|O_CREAT|O_CLOEXEC,0600);
  if(stream_lock<0||flock(stream_lock,LOCK_EX|LOCK_NB)!=0)throw std::runtime_error("Native reader stream already owned");
  auto host=memory_kib("/proc/meminfo");
  // This motion-specific binary is kept under the independent watchdog, which
  // checks project swap across all host PID namespaces throughout the session.
  const char *scope=std::getenv("CRUZR_MOTION_AUX_SCOPE");
  if(!scope||std::string(scope)!="project-v1")
   throw std::runtime_error("CRUZR_AUX_RESOURCE_DENIED: motion watchdog required");
  if(!host.count("MemAvailable:")||host["MemAvailable:"]<1536*1024)
   throw std::runtime_error("CRUZR_AUX_RESOURCE_DENIED: host memory headroom");
  struct rlimit address_limit;address_limit.rlim_cur=address_limit.rlim_max=uint64_t(cameras?2048:1536)*1024*1024;
  struct rlimit no_core{0,0};setrlimit(RLIMIT_CORE,&no_core);
  if(setrlimit(RLIMIT_AS,&address_limit)!=0)throw std::runtime_error("Reader memory limit could not be installed");
  resource_status();last_write_ns=mono_ns();
  if(cameras){
   zstd_lib=dlopen("libzstd.so.1",RTLD_NOW);if(!zstd_lib)throw std::runtime_error("Missing lossless zstd runtime");
   compress_bound=reinterpret_cast<size_t(*)(size_t)>(dlsym(zstd_lib,"ZSTD_compressBound"));
   compress_data=reinterpret_cast<size_t(*)(void*,size_t,const void*,size_t,int)>(dlsym(zstd_lib,"ZSTD_compress"));
   compression_error=reinterpret_cast<unsigned(*)(size_t)>(dlsym(zstd_lib,"ZSTD_isError"));
   if(!compress_bound||!compress_data||!compression_error)throw std::runtime_error("Invalid zstd symbols");
  }
  // DDS receive threads inherit this ordinary scheduling class. Demoting the
  // process before rclcpp::init also demoted DDS and let high-rate histories
  // backlog under CPU contention. Only output/compression workers are demoted.
  ::signal(SIGPIPE,SIG_IGN);rclcpp::init(argc,argv);
  auto options=rclcpp::NodeOptions().enable_rosout(false).start_parameter_services(false).start_parameter_event_publisher(false);
  auto node=std::make_shared<rclcpp::Node>("cruzr_native_cdr_reader",options);
  std::vector<std::shared_ptr<TimedSubscription>> subscriptions;J errors=J::object();
  for(auto it=config["topics"].begin();it!=config["topics"].end();++it){
   try{auto sub=std::make_shared<TimedSubscription>(*node,it.key(),it.value());node->get_node_topics_interface()->add_subscription(sub,nullptr);subscriptions.push_back(sub);}
   catch(const std::exception&e){errors[it.key()]=e.what();}
  }
  emit({{"event","ready"},{"catalog",config["catalog"]},{"definitions",config["definitions"]},{"errors",errors},
        {"reader","rclcpp_serialized_with_dds_publication_time"},{"control_publishers",0},
        {"resource_limits",{{"stream_id",stream},{"resident_plus_swap_mib",cameras?768:384},
                            {"address_space_mib",cameras?2048:1536},{"swap_scope","host_project_watchdog"}}},
        {"scheduling",{{"receive_policy",sched_getscheduler(0)},{"receive_nice",getpriority(PRIO_PROCESS,0)},
                       {"writer_nice_increment",10},{"realtime_priority_requested",false}}}});
  std::thread([]{char c;::read(0,&c,1);stopping=true;ready.notify_all();}).detach();
  auto write_frames=[] {
   // Linux nice() applies to the calling thread; leave DDS/executor at the
   // ordinary inherited priority while CPU-heavy output yields to control.
   ::nice(10);
   while(true){Frame frame;std::vector<Frame> batch;
    {std::unique_lock<std::mutex> lock(queue_mutex);ready.wait_for(lock,std::chrono::milliseconds(100),[]{return stopping||!queue.empty();});
     if(queue.empty()){if(stopping)break;continue;}frame=std::move(queue.front());queue.pop_front();
     if(!cameras){batch.push_back(std::move(frame));while(!queue.empty()&&batch.size()<64){batch.push_back(std::move(queue.front()));queue.pop_front();}}}
    if(!cameras){
     std::vector<uint8_t> wire;size_t consumed=0;
     for(auto &entry:batch){entry.meta["compressed_bytes"]=entry.data.size();auto header=entry.meta.dump();uint32_t len=header.size();
      auto ptr=reinterpret_cast<uint8_t*>(&len);wire.insert(wire.end(),ptr,ptr+4);wire.insert(wire.end(),header.begin(),header.end());wire.insert(wire.end(),entry.data.begin(),entry.data.end());consumed+=entry.data.size();}
     {std::lock_guard<std::mutex> lock(output_mutex);write_all(wire.data(),wire.size());}
     {std::lock_guard<std::mutex> lock(queue_mutex);pending-=consumed;}continue;
    }
    if(cameras){
     std::vector<uint8_t> packed(compress_bound(frame.data.size()));
     size_t size=compress_data(packed.data(),packed.size(),frame.data.data(),frame.data.size(),1);
     if(compression_error(size)){stopping=true;break;}packed.resize(size);frame.meta["codec"]="zstd";emit(frame.meta,packed);
    }else emit(frame.meta,frame.data);
    {std::lock_guard<std::mutex> lock(queue_mutex);pending-=frame.data.size();}
   }
  };
  std::vector<std::thread> writers;for(int i=0;i<(cameras?4:1);++i)writers.emplace_back(write_frames);
  rclcpp::executors::SingleThreadedExecutor executor;executor.add_node(node);auto start=Clock::now(),last=start;
  while(rclcpp::ok()&&!stopping&&Clock::now()-start<std::chrono::hours(24)){
   // Drain all ready subscriptions per wait-set collection. spin_once rebuilt
   // the wait set for every one of the ~4,000 command messages per second.
   executor.spin_some(std::chrono::milliseconds(5));
   std::this_thread::sleep_for(std::chrono::microseconds(100));
   if(Clock::now()-last>std::chrono::seconds(1)){
    auto resources=resource_status();
    if(mono_ns()-last_write_ns>10'000'000'000LL)resource_failure("output_consumer_stalled");
    if(stream=="inspection"&&Clock::now()-start>std::chrono::seconds(30))resource_failure("inspection_lifetime");
    J stats;{std::lock_guard<std::mutex> lock(queue_mutex);stats={{"event","stats"},{"queue_drops",drops},{"pending_bytes",pending},{"source_counts",sequences},{"resources",resources}};}
    // Never wait for SSH/stdout from the DDS executor: statistics share the
    // bounded output queue, so slow transport cannot block subscription takes.
    {std::lock_guard<std::mutex> lock(queue_mutex);
     if(queue.size()<16384)queue.push_back({std::move(stats),{}});}
    ready.notify_one();last=Clock::now();
   }
  }
  stopping=true;ready.notify_all();for(auto &writer:writers)writer.join();
  emit({{"event","finished"},{"queue_drops",drops},{"queued_at_shutdown",queue.size()}});executor.remove_node(node);node.reset();rclcpp::shutdown();return 0;
 }catch(const std::exception&e){std::cerr<<e.what()<<std::endl;return 2;}
}
