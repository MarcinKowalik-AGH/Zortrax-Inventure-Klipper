// SPDX-License-Identifier: GPL-3.0-or-later
#ifndef INVENTURE_LED_BREATH_H
#define INVENTURE_LED_BREATH_H

#include <stdint.h>

#define LED_BREATH_HZ 100u
#define LED_BREATH_PERIOD_MS 5000u
#define LED_BREATH_FRAMES (LED_BREATH_PERIOD_MS * LED_BREATH_HZ / 1000u)

static inline uint16_t
led_breath_level(uint16_t phase)
{
    unsigned half = LED_BREATH_FRAMES / 2u;
    unsigned ramp = phase <= half ? phase : LED_BREATH_FRAMES - phase;
    unsigned x = ramp * 256u / half;
    // Smoothstep easing with squared duty for the low-brightness portion.
    unsigned eased = (x * x * (768u - 2u * x) + 32768u) >> 16;
    return (eased * eased + 128u) >> 8;
}

#endif
