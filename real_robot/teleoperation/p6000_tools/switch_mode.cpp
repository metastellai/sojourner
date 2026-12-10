// One-shot ControlCenter work mode switch: argv = mode list, e.g. joystick teleop.
#include <cc_api_client/ubt_robot/api.h>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>
#include <chrono>
int main(int argc, char** argv) {
    const char* address = std::getenv("SINO_CRUZR_CC_ADDRESS");
    const char* id = std::getenv("SINO_CRUZR_API_ID");
    const char* token_file = std::getenv("SINO_CRUZR_TOKEN_FILE");
    if (!address || !id || !token_file || argc < 2) return 2;
    std::ifstream f(token_file); std::string token; std::getline(f, token);
    if (token.empty()) return 2;
    ubt::robot::Api api; ubt::robot::Api::Config config;
    config.address = address; config.api_id = id; config.token = token;
    if (!api.initialize(config)) return 3;
    api.start(); api.waitUntilConnected();
    for (int i = 1; i < argc; ++i) {
        auto r = api.requestSync("cc.api.work_mode.switch", {{"workMode", argv[i]}});
        std::cout << argv[i] << " code=" << r.error.code << " msg=" << r.error.message
                  << " result=" << (r.js_result.is_null() ? "null" : r.js_result.dump()) << std::endl;
        if (r.error.code != 0) { api.stop(); return 4; }
        if (i + 1 < argc) std::this_thread::sleep_for(std::chrono::seconds(4));
    }
    api.stop(); return 0;
}
