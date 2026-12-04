// SPDX-License-Identifier: GPL-3.0-or-later
// V9 front Power LED, confirmed active-high on PG13.
DECL_CONSTANT_STR("RESERVE_PINS_inventure_power_led", "PG13");
DECL_CONSTANT("INVENTURE_POWER_LED_ABI", 1);
DECL_CONSTANT("INVENTURE_POWER_LED_PERIOD_MS", 5000);

#define POWER_LED_PWM_TICKS (CONFIG_CLOCK_FREQ / 100u)
#define POWER_LED_CYCLE_FRAMES 500u
enum { POWER_LED_OFF, POWER_LED_ON, POWER_LED_BREATHE, POWER_LED_QUERY = 255 };
static struct gpio_out power_led_pin;
static uint8_t power_led_mode, power_led_falling;
static uint16_t power_led_phase;
static uint32_t power_led_high_ticks;

static uint16_t
power_led_brightness(uint16_t phase)
{
    unsigned half = POWER_LED_CYCLE_FRAMES / 2u;
    unsigned ramp = phase <= half ? phase : POWER_LED_CYCLE_FRAMES - phase;
    unsigned x = ramp * 256u / half;
    // Smoothstep easing with squared duty for the low-brightness portion.
    unsigned eased = (x * x * (768u - 2u * x) + 32768u) >> 16;
    return (eased * eased + 128u) >> 8;
}

static uint_fast8_t
power_led_edge(struct timer *timer)
{
    uint32_t duration;
    if (power_led_falling) {
        gpio_out_write(power_led_pin, 0);
        duration = POWER_LED_PWM_TICKS - power_led_high_ticks;
        power_led_falling = 0;
    } else {
        uint16_t level = power_led_brightness(power_led_phase);
        power_led_phase++;
        if (power_led_phase == POWER_LED_CYCLE_FRAMES)
            power_led_phase = 0;
        gpio_out_write(power_led_pin, level != 0);
        duration = POWER_LED_PWM_TICKS;
        if (level && level < 256) {
            power_led_falling = 1;
            power_led_high_ticks = duration * level / 256u;
            duration = power_led_high_ticks;
        }
    }
    uint32_t now = timer_read_time();
    uint32_t next = timer->waketime + duration;
    timer->waketime = timer_is_before(next, now + timer_from_us(16))
        ? now + duration : next;
    return SF_RESCHEDULE;
}

static struct timer power_led_timer = {.func = power_led_edge};

void
inventure_power_led_init(void)
{
    power_led_pin = gpio_out_setup(GPIO('G', 13), 1);
    power_led_mode = POWER_LED_ON;
}
DECL_INIT(inventure_power_led_init);

void
inventure_power_led_shutdown(void)
{
    // The scheduler already removed the PWM timer. Keep the power light on.
    power_led_mode = POWER_LED_ON;
    power_led_falling = 0;
    gpio_out_write(power_led_pin, 1);
}
DECL_SHUTDOWN(inventure_power_led_shutdown);

void
command_inventure_power_led(uint32_t *args)
{
    uint8_t request = args[0];
    uint8_t reject = request > POWER_LED_BREATHE && request != POWER_LED_QUERY;
    irqstatus_t flags = irq_save();
    if (request <= POWER_LED_BREATHE && request != power_led_mode) {
        if (power_led_mode == POWER_LED_BREATHE)
            sched_del_timer(&power_led_timer);
        power_led_mode = request;
        gpio_out_write(power_led_pin, request != POWER_LED_OFF);
        power_led_falling = 0;
        if (request == POWER_LED_BREATHE) {
            // Enter sleep from full brightness, then start fading out.
            power_led_phase = POWER_LED_CYCLE_FRAMES / 2u;
            power_led_timer.waketime = timer_read_time() + POWER_LED_PWM_TICKS;
            sched_add_timer(&power_led_timer);
        }
    }
    uint8_t mode = power_led_mode;
    irq_restore(flags);
    sendf("inventure_power_led_state mode=%c reject=%c", mode, reject);
}
DECL_COMMAND(command_inventure_power_led, "inventure_power_led mode=%c");
