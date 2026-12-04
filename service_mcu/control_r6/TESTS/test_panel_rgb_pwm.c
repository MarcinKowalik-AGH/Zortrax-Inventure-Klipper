// SPDX-License-Identifier: GPL-3.0-or-later
// Compile the production RGB driver against the timer and GPIOE model.
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define CONFIG_CLOCK_FREQ 120000000u
#define DECL_CONSTANT(name, value)
#define DECL_COMMAND(func, format)
#define DECL_COMMAND_FLAGS(func, flags, format)
#define DECL_SHUTDOWN(func)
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
static struct timer *pending, *error_pending;
static unsigned irq_depth, setup_count, add_count, remove_count;
static uint_fast8_t rgb_error_edge(struct timer *timer);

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
    struct timer **slot = timer->func == rgb_error_edge ? &error_pending : &pending;
    assert(irq_depth && !*slot && timer_is_before(now, timer->waketime));
    *slot = timer;
    add_count++;
}
static void sched_del_timer(struct timer *timer) {
    struct timer **slot = timer->func == rgb_error_edge ? &error_pending : &pending;
    assert(irq_depth && *slot == timer);
    *slot = NULL;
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

static void
error_step(unsigned mask)
{
    uint32_t deadline = now + CONFIG_CLOCK_FREQ;
    assert(error_pending == &rgb_error_timer && error_pending->waketime == deadline);
    while (pending && !timer_is_before(deadline, pending->waketime)) {
        now = pending->waketime;
        assert(pending->func(pending) == SF_RESCHEDULE);
    }
    now = deadline;
    assert(error_pending->func(error_pending) == SF_RESCHEDULE);
    assert(rgb_applied_mask == mask);
    expect_mask(pending && !rgb_on ? 0 : mask);
}

static void
scene(unsigned mask, unsigned level, unsigned effect)
{
    uint32_t args[] = {mask, level, effect};
    command_inventure_rgb_scene(args);
}

static void
exercise_scenes(void)
{
    scene(1, 16, RGB_ERROR);
    expect_mask(1);
    error_step(2);
    uint32_t next = error_pending->waketime;
    scene(1, 16, RGB_ERROR);
    assert(error_pending->waketime == next);
    error_step(4);
    scene(5, 16, RGB_STEADY);
    assert(!error_pending && !pending);
    expect_mask(5);

    now = UINT32_MAX - CONFIG_CLOCK_FREQ / 2;
    uint32_t start = now;
    scene(4, 16, RGB_BREATHE);
    uint32_t deadline = pending->waketime;
    scene(4, 16, RGB_BREATHE);
    assert(pending->waketime == deadline);
    for (unsigned frame = 0; frame < LED_BREATH_FRAMES; frame++) {
        unsigned phase = (frame + LED_BREATH_FRAMES / 2) % LED_BREATH_FRAMES;
        uint32_t duty = led_breath_level(phase);
        assert(now == start + frame * RGB_PERIOD);
        assert(rgb_breath_phase == (phase + 1) % LED_BREATH_FRAMES);
        expect_mask(duty ? 4 : 0);
        uint32_t duration = RGB_PERIOD;
        if (duty && duty < 256) {
            uint32_t high = RGB_PERIOD * duty / 256;
            edge(high, 0);
            duration -= high;
        }
        edge(duration, led_breath_level((phase + 1) % LED_BREATH_FRAMES) ? 4 : 0);
    }
    assert(now == start + 5u * CONFIG_CLOCK_FREQ);
    assert(rgb_applied_level == 16 && rgb_breathing);
    scene(4, 16, RGB_STEADY);  // Same color/level at the peak must still stop PWM.
    assert(!pending && !rgb_breathing);
    expect_mask(4);
    scene(4, 6, RGB_BREATHE);
    expect_mask(4);
    assert(rgb_on_ticks == RGB_PERIOD * 6 / 16);
    now = pending->waketime + 2 * RGB_PERIOD;
    assert(pending->func(pending) == SF_RESCHEDULE);
    assert(pending->waketime == now + RGB_PERIOD * 10 / 16);
    scene(1, 16, RGB_ERROR);
    assert(!pending && error_pending && !rgb_breathing);
    expect_mask(1);
    scene(2, 16, RGB_STEADY);
    assert(!error_pending);
    expect_mask(2);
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

    // A soft error sits above sleep and normal lighting. Duplicate reports
    // keep the original one-second deadline.
    arg[0] = 3;
    command_inventure_oled_sleep_light(arg);
    expect_mask(0);
    now = UINT32_MAX - CONFIG_CLOCK_FREQ/2;
    arg[0] = 1;
    command_inventure_rgb_error(arg);
    assert(error_pending == &rgb_error_timer && rgb_applied_level == 11);
    expect_mask(1);
    uint32_t first = error_pending->waketime;
    command_inventure_rgb_error(arg);
    assert(error_pending->waketime == first);
    error_step(2);
    arg[0] = 7;
    arg[1] = 6;
    command_inventure_rgb_pwm(arg);
    assert(rgb_applied_level == 6);
    expect_mask(2);
    error_step(4);
    error_step(1);
    arg[0] = 0;
    command_inventure_rgb_error(arg);
    assert(!error_pending && !pending && sleep_light_active);
    expect_mask(0);
    oled_restore_light();
    assert(pending == &rgb_timer && rgb_applied_level == 6);
    expect_mask(7);

    exercise_scenes();

    // The board trip first turns the light red. Klipper drops every timer,
    // and then invokes the production shutdown callbacks.
    arg[0] = 1;
    command_inventure_rgb_error(arg);
    error_step(2);
    board_fault = 123;
    inventure_fault_led();
    assert(!error_pending && !pending);
    expect_mask(1);
    inventure_rgb_error_shutdown();
    assert(error_pending == &rgb_error_timer);
    error_step(2);
    inventure_fault_led();
    expect_mask(2);
    arg[0] = 0;
    command_inventure_rgb_error(arg);
    arg[0] = 7;
    command_inventure_rgb_pwm(arg);
    command_inventure_rgb(arg);
    scene(0, 1, RGB_STEADY);
    scene(4, 16, RGB_BREATHE);
    expect_mask(2);
    error_step(4);
    error_step(1);
    now = error_pending->waketime + 2 * CONFIG_CLOCK_FREQ;
    assert(error_pending->func(error_pending) == SF_RESCHEDULE);
    assert(error_pending->waketime == now + CONFIG_CLOCK_FREQ);
    expect_mask(2);
    assert(!irq_depth && rgb_applied_level == 16);

    // A direct Klipper shutdown can reset the scheduler before the board
    // hook runs, including while the normal PWM timer was active.
    board_fault = 0;
    rgb_error_source = RGB_ERROR_NONE;
    error_pending = NULL;
    pending = NULL;
    scene(4, 16, RGB_BREATHE);
    assert(pending == &rgb_timer);
    pending = NULL;
    inventure_rgb_error_shutdown();
    board_fault = 255;
    inventure_fault_led();
    expect_mask(1);
    error_step(2);
    assert(error_pending == &rgb_error_timer && !rgb_running);
    puts("PASS all PWM masks and levels, 1 s RGB cycle, 5 s breathing, atomic handoff, wrap and local fault priority");
}
