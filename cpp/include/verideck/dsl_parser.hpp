#pragma once

#include "verideck/card_def.hpp"
#include <string>

namespace verideck {

class DslParser {
public:
    // 从文件路径加载并编译 .card 规则文件
    static CardDatabase parse_file(const std::string& filepath);

    // 从源码字符串编译 .card 规则
    static CardDatabase parse_source(const std::string& source);
};

} // namespace verideck
