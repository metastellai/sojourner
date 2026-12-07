#include "motion_sdk/data.h"
#include <array>
#include <iostream>
#include <map>
#include <string>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    ubt::robot::motion_sdk::MotionData loader, motion;
    if (!loader.Load(argv[1], motion) || motion.robot_ != "utars") return 3;
    const std::map<std::string, std::size_t> widths{
        {"left_arm",7},{"right_arm",7},{"head",2},{"waist",1},{"lifter",3},{"left_grip",9},{"right_grip",9}
    };
    if (motion.frames_.size()!=widths.size()) return 4;
    const auto &clock=motion.frames_.at("left_arm");
    for (const auto &[group, width] : widths) {
        const auto &frames=motion.frames_.at(group);
        if (frames.size()!=clock.size() || frames.size()<2) return 5;
        for (std::size_t i=0;i<frames.size();++i)
            if (frames[i].first!=clock[i].first || frames[i].second.size()!=width) return 6;
        std::cout << group << " frames=" << frames.size() << " width=" << width << '\n';
    }
    const auto &end=motion.frames_.at("right_grip").back().second;
    if (end[0]!=0 || end[1]!=0 || end[2]!=0 || end[3]!=0 || end[4]!=0 ||
        end[5]!=.035 || end[6]!=20 || end[7]!=35 || end[8]!=0) return 7;
    std::cout << "vendor MotionData::Load passed; no player or command client initialized\n";
}
