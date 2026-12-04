/* Exercise the exact V9 Power LED state machine and edge scheduler. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define CONFIG_CLOCK_FREQ 120000000u
#define GPIO(port, pin) (((port) - 'A') * 16 + (pin))
#define DECL_CONSTANT(name, value)
#define DECL_CONSTANT_STR(name, value)
#define DECL_INIT(function)
#define DECL_SHUTDOWN(function)
#define DECL_COMMAND(function, signature)
#define SF_RESCHEDULE 1

struct gpio_out {unsigned pin;};
struct timer {
    uint_fast8_t (*func)(struct timer *);
    uint32_t waketime;
};
typedef unsigned irqstatus_t;
static uint32_t now;
static unsigned high, linked, irq_masked;
static unsigned reply_mode, reply_reject;

static struct gpio_out gpio_out_setup(unsigned pin, unsigned value)
{
    assert(pin == GPIO('G', 13));
    high = value;
    return (struct gpio_out){.pin = pin};
}

static void gpio_out_write(struct gpio_out pin, unsigned value)
{
    assert(pin.pin == GPIO('G', 13));
    high = value;
}

static irqstatus_t irq_save(void)
{
    return irq_masked++;
}

static void irq_restore(irqstatus_t flags)
{
    assert(irq_masked == flags + 1);
    irq_masked = flags;
}

static uint32_t timer_read_time(void) {return now;}
static uint32_t timer_from_us(uint32_t duration) {return duration * 120u;}
static int timer_is_before(uint32_t a, uint32_t b) {return (int32_t)(a - b) < 0;}

static void sched_add_timer(struct timer *timer)
{
    assert(!linked && irq_masked && timer_is_before(now, timer->waketime));
    linked = 1;
}

static void sched_del_timer(struct timer *timer)
{
    assert(linked && irq_masked && timer->func);
    linked = 0;
}

static void sendf(const char *format, unsigned mode, unsigned reject)
{
    assert(strcmp(format, "inventure_power_led_state mode=%c reject=%c") == 0);
    assert(!irq_masked);
    reply_mode = mode;
    reply_reject = reject;
}

#include "../../../restored/panel_r30/inventure_power_led.inc"

static void request(uint32_t mode)
{
    command_inventure_power_led(&mode);
}

static uint32_t edge(void)
{
    assert(linked);
    uint32_t start = now = power_led_timer.waketime;
    assert(power_led_timer.func(&power_led_timer) == SF_RESCHEDULE);
    assert(timer_is_before(start, power_led_timer.waketime));
    return power_led_timer.waketime - start;
}

int main(void)
{
    inventure_power_led_init();
    request(POWER_LED_QUERY);
    assert(high && !linked && reply_mode == POWER_LED_ON && !reply_reject);
    request(POWER_LED_OFF);
    assert(!high && !linked && reply_mode == POWER_LED_OFF);
    request(128);
    assert(reply_mode == POWER_LED_OFF && reply_reject);

    now = UINT32_MAX - POWER_LED_PWM_TICKS * 3u;
    request(POWER_LED_BREATHE);
    assert(high && linked && reply_mode == POWER_LED_BREATHE && !reply_reject);
    uint32_t first = power_led_timer.waketime;
    unsigned darkest = 256, brightest = 0, prior = 256;
    for (unsigned frame = 0; frame < POWER_LED_CYCLE_FRAMES; frame++) {
        unsigned phase = (frame + POWER_LED_CYCLE_FRAMES / 2u) % POWER_LED_CYCLE_FRAMES;
        unsigned level = power_led_brightness(phase);
        assert(power_led_phase == phase);
        uint32_t elapsed = edge();
        assert(high == (level != 0));
        if (level && level < 256) {
            assert(elapsed == POWER_LED_PWM_TICKS * level / 256u);
            elapsed += edge();
            assert(!high);
        }
        assert(elapsed == POWER_LED_PWM_TICKS);
        assert(frame <= POWER_LED_CYCLE_FRAMES / 2u ? level <= prior : level >= prior);
        darkest = level < darkest ? level : darkest;
        brightest = level > brightest ? level : brightest;
        prior = level;
    }
    assert(darkest == 0 && brightest == 256);
    assert(power_led_timer.waketime - first == CONFIG_CLOCK_FREQ * 5u);
    uint32_t next = power_led_timer.waketime;
    request(POWER_LED_BREATHE);
    assert(power_led_timer.waketime == next);
    now = next + POWER_LED_PWM_TICKS * 2u;
    assert(power_led_timer.func(&power_led_timer) == SF_RESCHEDULE);
    assert(timer_is_before(now, power_led_timer.waketime));

    request(POWER_LED_ON);
    assert(high && !linked && reply_mode == POWER_LED_ON);
    request(POWER_LED_BREATHE);
    linked = 0; // Scheduler reset before DECL_SHUTDOWN.
    inventure_power_led_shutdown();
    assert(high && !linked && power_led_mode == POWER_LED_ON);
    puts("PASS PG13 boot, on/off, autonomous 5 s breathing through clock wrap, late edge and shutdown");
}
