#pragma once

#include <cctype>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace verideck::core {

// 轻量严格 JSON 值与递归下降解析器（零外部依赖，支持 \uXXXX 与 UTF-16 代理对）
struct JsonVal {
    enum class Type { Null, Bool, Number, String, Array, Object } type = Type::Null;
    bool b = false;
    double num = 0.0;
    std::string str;
    std::vector<JsonVal> arr;
    std::unordered_map<std::string, JsonVal> obj;
};

inline void append_utf8(std::string& out, uint32_t cp) {
    if (cp <= 0x7F) {
        out.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FF) {
        out.push_back(static_cast<char>(0xC0 | ((cp >> 6) & 0x1F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
        out.push_back(static_cast<char>(0xE0 | ((cp >> 12) & 0x0F)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0x10FFFF) {
        out.push_back(static_cast<char>(0xF0 | ((cp >> 18) & 0x07)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else {
        throw std::runtime_error("JSON invalid Unicode codepoint");
    }
}

inline std::string json_escape_str(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out.push_back(c); break;
        }
    }
    return out;
}

class MiniJsonParser {
public:
    explicit MiniJsonParser(std::string s) : s_(std::move(s)) {}

    JsonVal parse() {
        skip_ws();
        JsonVal v = parse_val();
        skip_ws();
        if (pos_ != s_.size()) {
            throw std::runtime_error("JSON trailing characters at offset " + std::to_string(pos_));
        }
        return v;
    }

private:
    std::string s_;
    std::size_t pos_ = 0;

    void skip_ws() {
        while (pos_ < s_.size() && std::isspace(static_cast<unsigned char>(s_[pos_]))) pos_++;
    }

    char peek() const {
        if (pos_ >= s_.size()) throw std::runtime_error("JSON unexpected end of input");
        return s_[pos_];
    }

    char get() {
        char c = peek();
        pos_++;
        return c;
    }

    uint32_t parse_hex4() {
        if (pos_ + 4 > s_.size()) {
            throw std::runtime_error("JSON truncated \\uXXXX escape");
        }
        uint32_t val = 0;
        for (int i = 0; i < 4; ++i) {
            char c = s_[pos_++];
            val <<= 4;
            if (c >= '0' && c <= '9') val |= static_cast<uint32_t>(c - '0');
            else if (c >= 'a' && c <= 'f') val |= static_cast<uint32_t>(10 + (c - 'a'));
            else if (c >= 'A' && c <= 'F') val |= static_cast<uint32_t>(10 + (c - 'A'));
            else throw std::runtime_error("JSON invalid hex digit in \\uXXXX escape");
        }
        return val;
    }

    JsonVal parse_val() {
        skip_ws();
        char c = peek();
        if (c == '{') return parse_obj();
        if (c == '[') return parse_arr();
        if (c == '"') { JsonVal v; v.type = JsonVal::Type::String; v.str = parse_str(); return v; }
        if (c == 't' || c == 'f') return parse_bool();
        if (c == 'n') return parse_null();
        if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) return parse_num();
        throw std::runtime_error(std::string("JSON unexpected char '") + c + "' at offset " + std::to_string(pos_));
    }

    JsonVal parse_obj() {
        JsonVal v;
        v.type = JsonVal::Type::Object;
        get(); // '{'
        skip_ws();
        if (peek() == '}') { get(); return v; }
        while (true) {
            skip_ws();
            if (peek() != '"') throw std::runtime_error("JSON expected string key");
            std::string key = parse_str();
            skip_ws();
            if (get() != ':') throw std::runtime_error("JSON expected ':' after key " + key);
            v.obj[key] = parse_val();
            skip_ws();
            char next = get();
            if (next == '}') break;
            if (next != ',') throw std::runtime_error("JSON expected ',' or '}'");
        }
        return v;
    }

    JsonVal parse_arr() {
        JsonVal v;
        v.type = JsonVal::Type::Array;
        get(); // '['
        skip_ws();
        if (peek() == ']') { get(); return v; }
        while (true) {
            v.arr.push_back(parse_val());
            skip_ws();
            char next = get();
            if (next == ']') break;
            if (next != ',') throw std::runtime_error("JSON expected ',' or ']'");
        }
        return v;
    }

    std::string parse_str() {
        if (get() != '"') throw std::runtime_error("JSON expected '\"'");
        std::string out;
        while (pos_ < s_.size()) {
            char c = get();
            if (c == '"') return out;
            if (c == '\\') {
                char esc = get();
                switch (esc) {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        uint32_t cp = parse_hex4();
                        if (cp >= 0xD800 && cp <= 0xDBFF) {
                            if (pos_ + 2 <= s_.size() && s_[pos_] == '\\' && s_[pos_ + 1] == 'u') {
                                pos_ += 2;
                                uint32_t lo = parse_hex4();
                                if (lo < 0xDC00 || lo > 0xDFFF) {
                                    throw std::runtime_error("JSON invalid UTF-16 low surrogate");
                                }
                                cp = 0x10000 + (((cp - 0xD800) << 10) | (lo - 0xDC00));
                            } else {
                                throw std::runtime_error("JSON unpaired UTF-16 high surrogate");
                            }
                        }
                        append_utf8(out, cp);
                        break;
                    }
                    default:
                        throw std::runtime_error(std::string("JSON unsupported escape \\") + esc);
                }
            } else {
                out.push_back(c);
            }
        }
        throw std::runtime_error("JSON unterminated string");
    }

    JsonVal parse_bool() {
        JsonVal v;
        v.type = JsonVal::Type::Bool;
        if (s_.compare(pos_, 4, "true") == 0) { pos_ += 4; v.b = true; return v; }
        if (s_.compare(pos_, 5, "false") == 0) { pos_ += 5; v.b = false; return v; }
        throw std::runtime_error("JSON invalid boolean");
    }

    JsonVal parse_null() {
        if (s_.compare(pos_, 4, "null") == 0) { pos_ += 4; return JsonVal{}; }
        throw std::runtime_error("JSON invalid null");
    }

    JsonVal parse_num() {
        std::size_t start = pos_;
        if (s_[pos_] == '-') pos_++;
        while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) pos_++;
        if (pos_ < s_.size() && s_[pos_] == '.') {
            pos_++;
            while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) pos_++;
        }
        if (pos_ < s_.size() && (s_[pos_] == 'e' || s_[pos_] == 'E')) {
            pos_++;
            if (pos_ < s_.size() && (s_[pos_] == '+' || s_[pos_] == '-')) pos_++;
            while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) pos_++;
        }
        JsonVal v;
        v.type = JsonVal::Type::Number;
        std::size_t consumed = 0;
        v.num = std::stod(s_.substr(start, pos_ - start), &consumed);
        if (consumed != (pos_ - start)) {
            throw std::runtime_error("JSON malformed number");
        }
        return v;
    }
};

} // namespace verideck::core
