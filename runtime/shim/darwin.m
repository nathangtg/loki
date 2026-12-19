#import <Foundation/Foundation.h>
#import <dispatch/dispatch.h>
#include <stdatomic.h>

static _Atomic int g_pressure = 0;
static dispatch_source_t g_source;

// Starts a kernel memory-pressure subscription; 0 = normal, 1 = warn, 2 = critical.
void loki_hw_start(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        g_source = dispatch_source_create(
            DISPATCH_SOURCE_TYPE_MEMORYPRESSURE, 0,
            DISPATCH_MEMORYPRESSURE_NORMAL | DISPATCH_MEMORYPRESSURE_WARN | DISPATCH_MEMORYPRESSURE_CRITICAL,
            dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
        dispatch_source_set_event_handler(g_source, ^{
            unsigned long data = dispatch_source_get_data(g_source);
            int level = (data & DISPATCH_MEMORYPRESSURE_CRITICAL) ? 2 : (data & DISPATCH_MEMORYPRESSURE_WARN) ? 1 : 0;
            atomic_store(&g_pressure, level);
        });
        dispatch_resume(g_source);
    });
}

int loki_memory_pressure(void) {
    return atomic_load(&g_pressure);
}

// NSProcessInfoThermalState: 0 nominal, 1 fair, 2 serious, 3 critical.
int loki_thermal_state(void) {
    @autoreleasepool {
        return (int)[[NSProcessInfo processInfo] thermalState];
    }
}
