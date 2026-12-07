#include "bus.h"
typedef struct { int id; } frame_t;
static int bus_open(void) { return 0; }
int bus_send(frame_t* f) {
    if (!bus_open()) { return -1; }
    return 0;
}
