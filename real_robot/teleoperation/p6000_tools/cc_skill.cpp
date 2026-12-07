// One-shot vendor skill launch: argv[1]=skillCode, argv[2]=json params; waits up to 60 s.
#include <cc_api_client/ubt_robot/api.h>
#include <cc_api_client/ubt_robot/skill.h>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>
int main(int argc, char** argv) {
    const char* address = std::getenv("SINO_CRUZR_CC_ADDRESS");
    const char* id = std::getenv("SINO_CRUZR_API_ID");
    const char* token_file = std::getenv("SINO_CRUZR_TOKEN_FILE");
    if (!address || !id || !token_file || argc < 3) return 2;
    std::ifstream f(token_file); std::string token; std::getline(f, token);
    ubt::robot::Api api; ubt::robot::Api::Config config;
    config.address = address; config.api_id = id; config.token = token;
    if (!api.initialize(config)) return 3;
    api.start(); api.waitUntilConnected();
    ubt::robot::Skill skill(api);
    auto work = skill.launch(argv[1], ubt::robot::Api::Json::parse(argv[2]));
    if (!work) { std::cout << "rejected" << std::endl; api.stop(); return 4; }
    auto r = work->waitUntilFinish(std::chrono::milliseconds(60000));
    using T = ubt::robot::Work::Result::Type;
    std::cout << (r.type == T::kSuccess ? "success " + r.js_succ_result.dump()
                : r.type == T::kFail ? "fail " + r.js_fail_reason.dump()
                : r.type == T::kStoped ? std::string("stopped") : std::string("timeout/other")) << std::endl;
    api.stop(); return r.type == T::kSuccess ? 0 : 5;
}
