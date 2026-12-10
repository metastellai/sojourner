// One-shot ControlCenter request: argv[1]=method, argv[2]=json params (optional).
#include <cc_api_client/ubt_robot/api.h>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>
int main(int argc, char** argv) {
    const char* address = std::getenv("SINO_CRUZR_CC_ADDRESS");
    const char* id = std::getenv("SINO_CRUZR_API_ID");
    const char* token_file = std::getenv("SINO_CRUZR_TOKEN_FILE");
    if (!address || !id || !token_file || argc < 2) return 2;
    std::ifstream f(token_file); std::string token; std::getline(f, token);
    ubt::robot::Api api; ubt::robot::Api::Config config;
    config.address = address; config.api_id = id; config.token = token;
    if (!api.initialize(config)) return 3;
    api.start(); api.waitUntilConnected();
    auto params = argc > 2 ? ubt::robot::Api::Json::parse(argv[2]) : ubt::robot::Api::Json::object();
    auto r = api.requestSync(argv[1], params);
    std::cout << "code=" << r.error.code << " msg=" << r.error.message << std::endl
              << (r.js_result.is_null() ? "null" : r.js_result.dump(1)) << std::endl;
    api.stop(); return r.error.code == 0 ? 0 : 4;
}
