// SPDX-License-Identifier: GPL-3.0-or-later
// Compile the production RGB driver against one scheduler slot and GPIOE.
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define CONFIG_CLOCK_FREQ 120000000u
#define DECL_CONSTANT(name, value)
#define DECL_COMMAND(func, format)
#define DECL_COMMAND_FLAGS(func, flags, format)
#define SF_RESCHEDULE 1
#define GPIO(port, pin) pin

typedef unsigned irqstatus_t;
struct timer {
    uint_fast8_t (*func)(struct timer *);
    uint32_t waketime;
};
static struct { uint32_t BSRR, ODR; } gpio;
#define GPIOE (&gpio)
static uint32_t now;
static uint8_t oled_active = 1, oled_latched, sleep_light_active, board_fault;
static struct timer *pending;
static unsigned irq_depth, setup_count, add_count, remove_count;

static irqstatus_t irq_save(void) { return irq_depth++; }
static void irq_restore(irqstatus_t flags) { assert(irq_depth == flags + 1); irq_depth = flags; }
static int inventure_board_fault(void) { return board_fault; }
static uint32_t timer_read_time(void) { return now; }
static uint32_t timer_from_us(unsigned us) { return us * 120; }
static int timer_is_before(uint32_t a, uint32_t b) { return (int32_t)(a-b) < 0; }
static void gpio_out_setup(unsigned pin, int level) {
    assert(irq_depth && pin >= 2 && pin <= 4 && level == 0);
    setup_count++;
}
static void sched_add_timer(struct timer *timer) {
    assert(irq_depth && !pending && timer_is_before(now, timer->waketime));
    pending = timer;
    add_count++;
}
static void sched_del_timer(struct timer *timer) {
    assert(irq_depth && pending == timer);
    pending = NULL;
    remove_count++;
}
static void sendf(const char *format, ...) { (void)format; }
static void shutdown(const char *reason) { puts(reason); abort(); }

#include "../../../restored/panel_r30/inventure_rgb_pwm.inc"

static void
expect_mask(unsigned mask)
{
    static const uint8_t pin[3] = {3, 2, 4};
    for (unsigned i = 0; i < 3; i++) {
        uint32_t flags = (mask & (1u << i) ? 1u : 1u << 16) << pin[i];
        assert((GPIOE->BSRR & ((1u | 1u << 16) << pin[i])) == flags);
    }
}

static void
edge(uint32_t elapsed, unsigned mask)
{
    uint32_t previous = now;
    assert(pending && pending->waketime == now + elapsed);
    now = pending->waketime;
    assert(pending->func(pending) == SF_RESCHEDULE);
    assert(now == previous + elapsed);
    expect_mask(mask);
}

int
main(void)
{
    uint32_t arg[] = {2, 1};
    command_inventure_rgb_pwm(arg);
    assert(setup_count == 3);
    for (unsigned mask = 0; mask <= 7; mask++) {
        for (unsigned level = 1; level <= 16; level++) {
            arg[0] = mask;
            arg[1] = level;
            command_inventure_rgb_pwm(arg);
            expect_mask(mask);
            if (mask && level < 16) {
                edge(RGB_PERIOD * level / 16, 0);
                edge(RGB_PERIOD * (16 - level) / 16, mask);
            } else {
                assert(!pending);
            }
        }
    }
    arg[0] = 7;
    arg[1] = 8;
    command_inventure_rgb_pwm(arg);
    now = pending->waketime + 3 * RGB_PERIOD;
    assert(pending->func(pending) == SF_RESCHEDULE);
    assert(pending->waketime == now + RGB_PERIOD/2);
    expect_mask(0);
    unsigned added = add_count, removed = remove_count;
    command_inventure_rgb_pwm(arg);
    assert(add_count == added && remove_count == removed);
    arg[0] = 1;
    command_inventure_oled_sleep_light(arg);
    expect_mask(5);
    arg[0] = 2;
    arg[1] = 11;
    command_inventure_rgb_pwm(arg);
    expect_mask(5);
    oled_restore_light();
    assert(pending && rgb_on_ticks == 11*RGB_PERIOD/16);
    expect_mask(2);
    arg[0] = 3;
    command_inventure_oled_sleep_light(arg);
    assert(!pending);
    expect_mask(0);
    arg[0] = 4;
    command_inventure_rgb(arg);
    assert(!sleep_light_active && pending);
    expect_mask(4);
    board_fault = 123;
    inventure_fault_led();
    arg[0] = 7;
    command_inventure_rgb_pwm(arg);
    command_inventure_rgb(arg);
    expect_mask(1);
    assert(!pending && !irq_depth && rgb_applied_level == 16);
    puts("PASS panel PWM across 8 masks and 16 levels, late timer, sleep, manual and fault");
}
