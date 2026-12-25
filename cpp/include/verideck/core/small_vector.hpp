#pragma once

#include <array>
#include <cstddef>
#include <vector>

namespace verideck {

// Zero-heap-allocation stack-inline vector for hot-path containers (e.g., ActionList).
// Spills seamlessly to std::vector if size exceeds InlineCap, so it never overflows.
template <typename T, std::size_t InlineCap>
class SmallVector {
public:
    SmallVector() = default;

    std::size_t size() const noexcept { return size_; }
    bool empty() const noexcept { return size_ == 0; }
    std::size_t capacity() const noexcept { return on_heap_ ? heap_buf_.capacity() : InlineCap; }
    bool using_heap() const noexcept { return on_heap_; }

    void clear() noexcept {
        size_ = 0;
        if (on_heap_) {
            heap_buf_.clear();
            on_heap_ = false;
        }
    }

    void reserve(std::size_t n) {
        if (n > InlineCap) {
            if (!on_heap_) {
                heap_buf_.reserve(n);
                heap_buf_.assign(inline_buf_.begin(), inline_buf_.begin() + static_cast<std::ptrdiff_t>(size_));
                on_heap_ = true;
            } else {
                heap_buf_.reserve(n);
            }
        }
    }

    void resize(std::size_t n, const T& val = T{}) {
        if (n <= InlineCap && !on_heap_) {
            for (std::size_t i = size_; i < n; ++i) inline_buf_[i] = val;
            size_ = n;
        } else {
            if (!on_heap_) {
                heap_buf_.assign(inline_buf_.begin(), inline_buf_.begin() + static_cast<std::ptrdiff_t>(size_));
                on_heap_ = true;
            }
            heap_buf_.resize(n, val);
            size_ = n;
        }
    }

    void push_back(const T& v) {
        if (!on_heap_) {
            if (size_ < InlineCap) {
                inline_buf_[size_++] = v;
                return;
            }
            heap_buf_.reserve(InlineCap * 2);
            heap_buf_.assign(inline_buf_.begin(), inline_buf_.end());
            on_heap_ = true;
        }
        heap_buf_.push_back(v);
        ++size_;
    }

    template <typename... Args>
    void emplace_back(Args&&... args) {
        push_back(T{std::forward<Args>(args)...});
    }

    T* data() noexcept { return on_heap_ ? heap_buf_.data() : inline_buf_.data(); }
    const T* data() const noexcept { return on_heap_ ? heap_buf_.data() : inline_buf_.data(); }

    T& operator[](std::size_t i) noexcept { return data()[i]; }
    const T& operator[](std::size_t i) const noexcept { return data()[i]; }

    T& front() noexcept { return data()[0]; }
    const T& front() const noexcept { return data()[0]; }
    T& back() noexcept { return data()[size_ - 1]; }
    const T& back() const noexcept { return data()[size_ - 1]; }

    T* begin() noexcept { return data(); }
    T* end() noexcept { return data() + size_; }
    const T* begin() const noexcept { return data(); }
    const T* end() const noexcept { return data() + size_; }

private:
    std::array<T, InlineCap> inline_buf_{};
    std::vector<T> heap_buf_;
    std::size_t size_ = 0;
    bool on_heap_ = false;
};

} // namespace verideck
