// SPDX-License-Identifier: GPL-3.0-or-later
#include "inventure_led_breath.h"

// Klipper command declarations in an include need their own line range.
#line 40000 "inventure_rgb_pwm.inc"
// One 100 Hz timer for the three active-high Inventure chamber-light pins.
DECL_CONSTANT("INVENTURE_RGB_PWM_ABI", 1);
DECL_CONSTANT("INVENTURE_RGB_ERROR_CYCLE_MS", 1000);
DECL_CONSTANT("INVENTURE_RGB_SCENE_ABI", 1);
DECL_CONSTANT("INVENTURE_RGB_BREATH_PERIOD_MS", LED_BREATH_PERIOD_MS);

#define RGB_PINS ((1u << 3) | (1u << 2) | (1u << 4))
#define RGB_PERIOD (CONFIG_CLOCK_FREQ / LED_BREATH_HZ)
#define RGB_MAX_LEVEL 16u

static uint_fast8_t rgb_edge(struct timer *timer);
static struct timer rgb_timer = {.func = rgb_edge};
static uint32_t rgb_on_ticks, rgb_on_bsrr;
static uint8_t rgb_configured, rgb_running, rgb_on;
static uint8_t rgb_mask, rgb_level = RGB_MAX_LEVEL, sleep_mask;
static uint8_t rgb_applied_mask, rgb_applied_level;
enum { RGB_ERROR_NONE, RGB_ERROR_HOST, RGB_ERROR_LOCAL };
static uint8_t rgb_error_source, rgb_error_index;
enum { RGB_STEADY, RGB_ERROR, RGB_BREATHE };
static uint8_t rgb_breathing;
static uint16_t rgb_breath_phase;

static void
rgb_set_mask(uint8_t mask)
{
    uint32_t pins = ((mask & 1u) << 3) | ((mask & 2u) << 1) | ((mask & 4u) << 2);
    rgb_applied_mask = mask;
    rgb_on_bsrr = ((RGB_PINS ^ pins) << 16) | pins;
}

static uint_fast8_t
rgb_error_edge(struct timer *timer)
{
    rgb_error_index = rgb_error_index == 2 ? 0 : rgb_error_index + 1;
    rgb_set_mask(1u << rgb_error_index);
    // A host-reported error uses the selected brightness. Change color
    // without cutting through the low phase of an active PWM period.
    if (rgb_applied_level == RGB_MAX_LEVEL || rgb_on)
        GPIOE->BSRR = rgb_on_bsrr;
    uint32_t next = timer->waketime + CONFIG_CLOCK_FREQ;
    uint32_t now = timer_read_time();
    timer->waketime = timer_is_before(next, now + timer_from_us(16))
        ? now + CONFIG_CLOCK_FREQ : next;
    return SF_RESCHEDULE;
}
static struct timer rgb_error_timer = {.func = rgb_error_edge};

static uint32_t
rgb_breath_frame(void)
{
    uint32_t duty = (led_breath_level(rgb_breath_phase) * rgb_level + 8u) / RGB_MAX_LEVEL;
    if (++rgb_breath_phase == LED_BREATH_FRAMES)
        rgb_breath_phase = 0;
    rgb_applied_level = (duty * RGB_MAX_LEVEL + 255u) / 256u;
    GPIOE->BSRR = duty ? rgb_on_bsrr : RGB_PINS << 16;
    rgb_on = duty && duty < 256;
    if (!rgb_on)
        return RGB_PERIOD;
    rgb_on_ticks = RGB_PERIOD * duty / 256u;
    return rgb_on_ticks;
}

static uint_fast8_t
rgb_edge(struct timer *timer)
{
    uint32_t duration;
    if (rgb_breathing && !rgb_on) {
        duration = rgb_breath_frame();
    } else {
        rgb_on = !rgb_on;
        GPIOE->BSRR = rgb_on ? rgb_on_bsrr : RGB_PINS << 16;
        duration = rgb_on ? rgb_on_ticks : RGB_PERIOD - rgb_on_ticks;
    }
    uint32_t next = timer->waketime + duration;
    uint32_t now = timer_read_time();
    // Rephase after a late dispatch; decorative PWM must never catch up
    // with a burst of overdue scheduler callbacks.
    timer->waketime = timer_is_before(next, now + timer_from_us(16))
        ? now + duration : next;
    return SF_RESCHEDULE;
}

static void
rgb_setup(void)
{
    if (!rgb_configured) {
        gpio_out_setup(GPIO('E', 3), 0);
        gpio_out_setup(GPIO('E', 2), 0);
        gpio_out_setup(GPIO('E', 4), 0);
        rgb_configured = 1;
    }
}

static void
rgb_stop_pwm(void)
{
    if (rgb_running)
        sched_del_timer(&rgb_timer);
    rgb_running = rgb_breathing = rgb_on = 0;
}

// Called with interrupts masked by the command handler or fault path.
static void
rgb_apply(uint8_t mask, uint8_t level)
{
    if (rgb_configured && !rgb_breathing
        && mask == rgb_applied_mask && level == rgb_applied_level)
        return;
    rgb_setup();
    rgb_stop_pwm();
    rgb_applied_level = level;
    rgb_set_mask(mask);
    GPIOE->BSRR = rgb_on_bsrr;
    if (mask && level < RGB_MAX_LEVEL) {
        rgb_on = 1;
        rgb_on_ticks = RGB_PERIOD * level / RGB_MAX_LEVEL;
        rgb_timer.waketime = timer_read_time() + rgb_on_ticks;
        rgb_running = 1;
        sched_add_timer(&rgb_timer);
    }
}

static void
rgb_start_breath(uint8_t mask)
{
    rgb_setup();
    rgb_stop_pwm();
    rgb_set_mask(mask);
    rgb_breath_phase = LED_BREATH_FRAMES / 2u;
    rgb_breathing = rgb_running = 1;
    uint32_t duration = rgb_breath_frame();
    rgb_timer.waketime = timer_read_time() + duration;
    sched_add_timer(&rgb_timer);
}

static void
rgb_apply_requested(void)
{
    if (rgb_error_source == RGB_ERROR_HOST)
        rgb_apply(rgb_applied_mask, rgb_level);
    else if (rgb_error_source == RGB_ERROR_NONE)
        rgb_apply(sleep_light_active ? sleep_mask : rgb_mask, rgb_level);
}

static void
rgb_start_error(uint8_t source)
{
    rgb_error_source = source;
    rgb_error_index = 0;
    rgb_apply(1, source == RGB_ERROR_LOCAL ? RGB_MAX_LEVEL : rgb_level);
    rgb_error_timer.waketime = timer_read_time() + CONFIG_CLOCK_FREQ;
    sched_add_timer(&rgb_error_timer);
}

static void
rgb_clear_host_error(void)
{
    if (rgb_error_source == RGB_ERROR_HOST) {
        sched_del_timer(&rgb_error_timer);
        rgb_error_source = RGB_ERROR_NONE;
    }
}

void
inventure_rgb_error_shutdown(void)
{
    // sched_timer_reset has removed both lighting timers. Start the fault
    // indication here so it survives the reset and needs no host traffic.
    irqstatus_t flags = irq_save();
    rgb_running = 0;
    sleep_light_active = 0;
    rgb_start_error(RGB_ERROR_LOCAL);
    irq_restore(flags);
}
DECL_SHUTDOWN(inventure_rgb_error_shutdown);

static void
oled_restore_light(void)
{
    irqstatus_t flags = irq_save();
    if (sleep_light_active) {
        sleep_light_active = 0;
        if (!oled_latched && !inventure_board_fault())
            rgb_apply_requested();
    }
    irq_restore(flags);
}

void
command_inventure_oled_sleep_light(uint32_t *args)
{
    uint32_t mode = args[0];
    if (!mode) {
        oled_restore_light();
        return;
    }
    irqstatus_t flags = irq_save();
    if (mode <= 3 && oled_active && !oled_latched && !inventure_board_fault()) {
        if (!rgb_configured) {
            uint32_t latch = GPIOE->ODR;
            rgb_mask = ((latch >> 3) & 1u) | (((latch >> 2) & 1u) << 1)
                | (((latch >> 4) & 1u) << 2);
        }
        sleep_light_active = 1;
        sleep_mask = mode == 1 ? 5 : mode == 2 ? 7 : 0;
        rgb_apply_requested();
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_oled_sleep_light, "inventure_oled_sleep_light mode=%c");

void
inventure_fault_led(void)
{
    irqstatus_t flags = irq_save();
    sleep_light_active = 0;
    if (rgb_error_source != RGB_ERROR_LOCAL) {
        if (rgb_error_source == RGB_ERROR_HOST)
            sched_del_timer(&rgb_error_timer);
        // The board calls this before invoking Klipper shutdown. Show red
        // immediately, then let the shutdown callback start the cadence.
        rgb_error_source = RGB_ERROR_LOCAL;
        rgb_apply(1, RGB_MAX_LEVEL);
    }
    irq_restore(flags);
}

void
command_inventure_rgb(uint32_t *args)
{
    if (args[0] > 7)
        shutdown("Inventure invalid RGB mask");
    irqstatus_t flags = irq_save();
    if (!oled_latched && !inventure_board_fault()) {
        sleep_light_active = 0;
        rgb_mask = args[0];
        rgb_apply_requested();
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_rgb, "inventure_rgb mask=%c");

void
command_inventure_rgb_pwm(uint32_t *args)
{
    uint32_t mask = args[0], level = args[1];
    if (mask > 7 || !level || level > RGB_MAX_LEVEL)
        shutdown("Inventure invalid RGB PWM");
    irqstatus_t flags = irq_save();
    if (!oled_latched && !inventure_board_fault()) {
        rgb_mask = mask;
        rgb_level = level;
        rgb_apply_requested();
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_rgb_pwm, "inventure_rgb_pwm mask=%c level=%c");

void
command_inventure_rgb_error(uint32_t *args)
{
    irqstatus_t flags = irq_save();
    if (!oled_latched && !inventure_board_fault() && rgb_error_source != RGB_ERROR_LOCAL) {
        if (args[0] == 1 && rgb_error_source == RGB_ERROR_NONE) {
            rgb_start_error(RGB_ERROR_HOST);
        } else if (args[0] == 0 && rgb_error_source == RGB_ERROR_HOST) {
            rgb_clear_host_error();
            rgb_apply_requested();
        }
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_rgb_error, "inventure_rgb_error active=%c");

void
command_inventure_rgb_scene(uint32_t *args)
{
    uint32_t mask = args[0], level = args[1], effect = args[2];
    if (mask > 7 || !level || level > RGB_MAX_LEVEL || effect > RGB_BREATHE
        || (effect == RGB_BREATHE && !mask))
        return;
    irqstatus_t flags = irq_save();
    if (!oled_latched && !inventure_board_fault() && rgb_error_source != RGB_ERROR_LOCAL) {
        rgb_mask = mask;
        rgb_level = level;
        sleep_light_active = 0;
        if (effect == RGB_ERROR) {
            if (rgb_error_source == RGB_ERROR_NONE)
                rgb_start_error(RGB_ERROR_HOST);
            else
                rgb_apply_requested();
        } else {
            rgb_clear_host_error();
            if (effect == RGB_BREATHE) {
                if (!rgb_breathing || mask != rgb_applied_mask)
                    rgb_start_breath(mask);
            } else {
                rgb_apply_requested();
            }
        }
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_rgb_scene, "inventure_rgb_scene mask=%c level=%c effect=%c");

void
command_inventure_rgb_query(uint32_t *args)
{
    (void)args;
    irqstatus_t flags = irq_save();
    uint8_t mask = rgb_mask, level = rgb_level, sleeping = sleep_light_active || rgb_breathing;
    uint8_t applied_mask = rgb_applied_mask, applied_level = rgb_applied_level;
    uint8_t fault = inventure_board_fault();
    irq_restore(flags);
    sendf("inventure_rgb_state mask=%c level=%c applied_mask=%c applied_level=%c sleep=%c fault=%c",
          mask, level, applied_mask, applied_level, sleeping, fault);
}
DECL_COMMAND_FLAGS(command_inventure_rgb_query, HF_IN_SHUTDOWN, "inventure_rgb_query");
