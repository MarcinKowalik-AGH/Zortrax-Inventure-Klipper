// SPDX-License-Identifier: GPL-3.0-or-later
// Klipper command declarations in an include need their own line range.
#line 40000 "inventure_rgb_pwm.inc"
// One 100 Hz timer for the three active-high Inventure chamber-light pins.
DECL_CONSTANT("INVENTURE_RGB_PWM_ABI", 1);

#define RGB_PINS ((1u << 3) | (1u << 2) | (1u << 4))
#define RGB_PERIOD (CONFIG_CLOCK_FREQ / 100u)
#define RGB_MAX_LEVEL 16u

static uint_fast8_t rgb_edge(struct timer *timer);
static struct timer rgb_timer = {.func = rgb_edge};
static uint32_t rgb_on_ticks, rgb_on_bsrr;
static uint8_t rgb_configured, rgb_running, rgb_on;
static uint8_t rgb_mask, rgb_level = RGB_MAX_LEVEL, sleep_mask;
static uint8_t rgb_applied_mask, rgb_applied_level;

static uint_fast8_t
rgb_edge(struct timer *timer)
{
    rgb_on = !rgb_on;
    GPIOE->BSRR = rgb_on ? rgb_on_bsrr : RGB_PINS << 16;
    uint32_t duration = rgb_on ? rgb_on_ticks : RGB_PERIOD - rgb_on_ticks;
    uint32_t next = timer->waketime + duration;
    uint32_t now = timer_read_time();
    // Rephase after a late dispatch; decorative PWM must never catch up
    // with a burst of overdue scheduler callbacks.
    timer->waketime = timer_is_before(next, now + timer_from_us(16))
        ? now + duration : next;
    return SF_RESCHEDULE;
}

// Called with interrupts masked by the command handler or fault path.
static void
rgb_apply(uint8_t mask, uint8_t level)
{
    if (!rgb_configured) {
        gpio_out_setup(GPIO('E', 3), 0);
        gpio_out_setup(GPIO('E', 2), 0);
        gpio_out_setup(GPIO('E', 4), 0);
        rgb_configured = 1;
    } else if (mask == rgb_applied_mask && level == rgb_applied_level) {
        return;
    }
    if (rgb_running) {
        sched_del_timer(&rgb_timer);
        rgb_running = 0;
    }
    rgb_applied_mask = mask;
    rgb_applied_level = level;
    uint32_t pins = ((mask & 1u) << 3) | ((mask & 2u) << 1) | ((mask & 4u) << 2);
    rgb_on_bsrr = ((RGB_PINS ^ pins) << 16) | pins;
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
oled_restore_light(void)
{
    irqstatus_t flags = irq_save();
    if (sleep_light_active) {
        sleep_light_active = 0;
        if (!oled_latched && !inventure_board_fault())
            rgb_apply(rgb_mask, rgb_level);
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
        rgb_apply(sleep_mask, rgb_level);
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_oled_sleep_light, "inventure_oled_sleep_light mode=%c");

void
inventure_fault_led(void)
{
    irqstatus_t flags = irq_save();
    sleep_light_active = 0;
    rgb_apply(1, RGB_MAX_LEVEL);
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
        rgb_apply(rgb_mask, rgb_level);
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
        rgb_apply(sleep_light_active ? sleep_mask : rgb_mask, rgb_level);
    }
    irq_restore(flags);
}
DECL_COMMAND(command_inventure_rgb_pwm, "inventure_rgb_pwm mask=%c level=%c");

void
command_inventure_rgb_query(uint32_t *args)
{
    (void)args;
    irqstatus_t flags = irq_save();
    uint8_t mask = rgb_mask, level = rgb_level, sleeping = sleep_light_active;
    uint8_t applied_mask = rgb_applied_mask, applied_level = rgb_applied_level;
    uint8_t fault = inventure_board_fault();
    irq_restore(flags);
    sendf("inventure_rgb_state mask=%c level=%c applied_mask=%c applied_level=%c sleep=%c fault=%c",
          mask, level, applied_mask, applied_level, sleeping, fault);
}
DECL_COMMAND_FLAGS(command_inventure_rgb_query, HF_IN_SHUTDOWN, "inventure_rgb_query");
