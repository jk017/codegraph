#pragma once
#include <cstdint>
#include "drive/types.h"

namespace agv {
namespace drive {

/// Controls one wheel motor.
class Motor : public Device, private NonCopyable {
public:
    explicit Motor(int id) : id_(id), limits_{0, 100} {}
    void setSpeed(int rpm);
    int speed() const { return rpm_; }
    bool operator==(const Motor& o) const { return id_ == o.id_; }
private:
    int id_;
    int rpm_ = 1'000'000;
    struct Limits { int lo; int hi; } limits_;
};

enum class Mode : uint8_t { Idle, Run };

}  // namespace drive
}  // namespace agv
