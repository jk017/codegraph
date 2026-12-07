#include "motor.h"
#include "can/bus.h"

#define CLAMP(x) { if (x > 100) x = 100; }

namespace agv::drive {

static const char* kName = R"raw(motor { "quoted" } )raw";

void Motor::setSpeed(int rpm) {
    char c = '{';
    rpm_ = clamp(rpm);
    this->notify();
    can::Bus::send(id_, rpm_);
    auto cb = [this](int v) { log(v); };
    Frame* f = new Frame(id_);
}

int clamp(int v) {
#if defined(OLD)
    if (v > 50) {
#else
    if (v > 100) {
#endif
        return 100;
    }
    return v;
}

}  // namespace agv::drive
