"""Build the R29 STEP paths with the 224-tick pulse period and ARM hot path."""
import shutil
import subprocess

from apply_inventure_home_r24 import ROOT, replace
from apply_inventure_xy_step_r29 import RELEASE as PREVIOUS, overlay as parent_overlay

RELEASE = 'RC8-CONTROL-R7-HOME-R30-XY-STEP-224-DIR'


def overlay(destination, *, native_z_uart=False, panel_controls=False, mcu_temperature=False,
            nozzle_offsets=False, power_led=False, oem_alignment=False):
    if power_led and not panel_controls:
        raise ValueError('The Power LED extension requires the R30 panel controls')
    source = parent_overlay(destination)
    for path in source.iterdir():
        if path.suffix in ('.c', '.inc', '.h', '.py'):
            path.write_text(path.read_text().replace(PREVIOUS, RELEASE))

    header = source/'inventure_xy_step.h'
    text = header.read_text()
    text = replace(text, 'INVENTURE_XY_MIN_LOW = 294,     // Same minimum low interval as the M300.',
                   'INVENTURE_XY_MIN_LOW = 90,      // 0.75 us physical low-time floor.')
    text = replace(text, 'INVENTURE_XY_MIN_PERIOD = 660, // r0323 TIM6: (10 + 1) / 2 MHz = 5.5 us.',
                   'INVENTURE_XY_MIN_PERIOD = 448, // 224 timer ticks: HIGH 147, LOW 77.')
    text = replace(text, 'INVENTURE_XY_SETUP = 240,',
                   'INVENTURE_XY_SETUP = 150,      // Start TIM3 with CNT in the PWM low phase.')
    header.write_text(text)

    board = source/'inventure_xy_step.inc'
    text = board.read_text()
    include = '_Static_assert(CONFIG_CLOCK_FREQ == 120000000, "Inventure STEP timer clock");'
    text = replace(text, include, include + '''
_Static_assert(INVENTURE_XY_SETUP <= INVENTURE_XY_MIN_PERIOD - INVENTURE_XY_FAST_HIGH,
               "TIM3 start must remain in the PWM low phase");''')
    text = replace(text, 'DECL_CONSTANT("INVENTURE_XY_STEP_TIMER_ABI", 2);',
                   'DECL_CONSTANT("INVENTURE_XY_STEP_TIMER_ABI", 3);')
    board.write_text(text + 'DECL_CONSTANT("INVENTURE_XY_STEP_LOW_FLOOR_TICKS", INVENTURE_XY_MIN_LOW);\n')

    stepper = source/'inventure_stepper_timer.inc'
    text = stepper.read_text()
    text = replace(text, 'static void\nstepper_xy_plan(struct stepper *s)',
                   '#include "board/inventure_xy_step_fast.inc"\n\n'
                   'static void\nstepper_xy_plan(struct stepper *s)')
    text = replace(text, '''stepper_xy_plan(struct stepper *s)
{
    if (!s->xy_axis || s->stop_signal.func) {''',
                   '''stepper_xy_plan(struct stepper *s)
{
    if (s->xy_mode == XY_ONE_RUNNING) {
        s->xy_count = s->count / 2;
        s->xy_first = s->time.waketime;
        s->time.waketime -= INVENTURE_XY_ONE_WAKE_ADVANCE;
        return;
    }
    if (!s->xy_axis || s->stop_signal.func) {''')
    text = replace(text, '''    // Klipper's first gap was used to position waketime. Look at the
    // shortest subsequent gap when an accelerating block crosses the threshold.
    uint32_t shortest = s->interval;
    if (s->add < 0 && pulses > 2)
        shortest += s->add * (int32_t)(pulses - 2);''',
                   '''    uint32_t shortest = stepper_xy_shortest_period(s->interval, s->add, pulses);''')
    text = replace(text, '''    if (!s->add && pulses >= 32 && s->interval >= INVENTURE_XY_MIN_PERIOD) {
        stepper_xy_release_one(s);
        s->xy_mode = XY_PLANNED;
    }''', '''    if (!s->add && !(s->interval & 1) && s->interval >= INVENTURE_XY_MIN_PERIOD) {
        stepper_xy_join_constant_moves(s);
        uint32_t now = timer_read_time();
        uint32_t eligible = timer_is_before(now, s->time.waketime) ? s->time.waketime : now;
        // Keep the host clock authoritative. If a block handoff consumed a
        // full period, let one-shots close the gap inside the LOW-time floor
        // instead of starting another constant train on a shifted clock.
        if (s->count >= 64 && (int32_t)(eligible - s->next_step_time) < (int32_t)s->interval) {
            stepper_xy_release_one(s);
            s->xy_mode = XY_PLANNED;
        }
    }''')
    text = replace(text, '''    uint32_t now = timer_read_time();
    if (*s->xy_oneshot & 1u || (int32_t)(now - s->next_step_time) > (int32_t)timer_from_us(1000))
        shutdown("Inventure XY one-shot missed its deadline");
    *s->xy_oneshot = INVENTURE_XY_ONESHOT_START;
    uint32_t earliest = timer_read_time() + INVENTURE_XY_ONESHOT_GAP;''',
                   '''    uint32_t fired = stepper_xy_one_emit(s->xy_oneshot, s->xy_first,
                                          s->next_step_time);
    uint32_t earliest = fired + INVENTURE_XY_ONESHOT_GAP;''')
    text = replace(text, '''    if (unlikely(!remaining)) {
        // Keep the queue busy''',
                   '''    if (unlikely(!remaining)) {
        if (stepper_xy_can_chain_one(s)) {
            inventure_xy_one_record(s->xy_axis, s->xy_count);
            s->time.waketime = earliest;
            return stepper_load_next(s);
        }
        // Keep the queue busy''')
    text = replace(text, '''    s->time.waketime = timer_is_before(s->next_step_time, earliest)
        ? earliest : s->next_step_time;''',
                   '''    s->xy_first = timer_is_before(s->next_step_time, earliest)
        ? earliest : s->next_step_time;
    s->time.waketime = s->xy_first - INVENTURE_XY_ONE_WAKE_ADVANCE;''')
    stepper.write_text(text)
    shutil.copy2(ROOT/'restored/xy_step_r30/inventure_xy_step_fast.inc', source)

    script = source/'build_thermal_test.py'
    text = replace(script.read_text(), "'inventure_stepper_timer.inc',",
                   "'inventure_stepper_timer.inc', 'inventure_xy_step_fast.inc',")
    script.write_text(text)
    if native_z_uart:
        install_native_z_uart(source)
    if panel_controls:
        install_panel_controls(source)
    if power_led:
        install_power_led(source)
    if mcu_temperature:
        script.write_text(replace(
            script.read_text(), '    base.apply_rc7(root, original, expected)\n',
            '    base.apply_rc7(root, original, expected)\n'
            f'    sys.path.insert(0, {str(ROOT/"ci")!r})\n'
            '    from apply_inventure_xy_step_r30 import patch_temperature_adc\n'
            '    patch_temperature_adc(root)\n'))
        script.write_text(replace(
            script.read_text(), "    provenance['version'] = MCU_RELEASE\n",
            "    provenance['version'] = MCU_RELEASE\n"
            "    provenance['patched_sha256']['src/stm32/adc.c'] = "
            "base.sha((root/'src/stm32/adc.c').read_bytes())\n"))
    if nozzle_offsets:
        names = ('inventure_nozzle_offsets.h', 'inventure_nozzle_offsets_bank.h', 'inventure_nozzle_offsets.inc')
        for name in names:
            shutil.copy2(ROOT/'restored/nozzle_offsets_r30'/name, source/name)
        board = source/'inventure_board.c'
        board.write_text(replace(board.read_text(), '#include "inventure_information.inc"',
            'static uint8_t offset_write_pending;\n#include "inventure_information.inc"\n'
            '#include "inventure_nozzle_offsets.inc"'))
        info = source/'inventure_information.inc'
        # Both genuine F207 footprints have the same sectors 2 and 3. The
        # archived SWD readback of the V9 in this project is 256 KiB.
        text = replace(info.read_text(),
            ''' return ((*(volatile uint32_t*)0xe0042000u&0xfffu)==0x411u
         &&*(volatile uint16_t*)0x1fff7a22u==1024u);''',
            ''' unsigned kib = *(volatile uint16_t*)0x1fff7a22u;
 return ((*(volatile uint32_t*)0xe0042000u&0xfffu)==0x411u && (kib==256u || kib==1024u));''')
        text = replace(text, 'if(info_request.active||!info_idle()',
                       'if(info_request.active||offset_write_pending||!info_idle()')
        # TIM2 belongs to the R30 XY pulse counter. Like the M300 Flash
        # worker, time BSY from the free-running core clock in SRAM.
        info.write_text(replace(text, 'volatile uint32_t *clock=(void*)0x40000024u;',
                                'volatile uint32_t *clock=&DWT->CYCCNT;'))
        script = source/'build_thermal_test.py'
        anchor = "'inventure_factory_info.h', 'inventure_information.inc',"
        text = replace(script.read_text(), anchor, anchor + '\n                 '
                       + ', '.join(map(repr, names)) + ',')
        anchor = '    patch_scheduler(root)\n'
        script.write_text(replace(text, anchor, anchor
            + '    from apply_inventure_xy_step_r30 import patch_flash_resume\n'
            + '    patch_flash_resume(root)\n'
            + "    provenance['patched_sha256']['src/adccmds.c'] = "
              "base.sha((root/'src/adccmds.c').read_bytes())\n"))
    if oem_alignment:
        install_oem_alignment(source)
    return source


def install_oem_alignment(source):
    subprocess.run(['git', 'apply', '--no-index', '--whitespace=error-all',
                    str(ROOT/'ci/oem-alignment-mcu.patch')], cwd=source, check=True)


def patch_flash_resume(root):
    adc = root/'src/adccmds.c'
    anchor = 'void\ncommand_config_analog_in(uint32_t *args)\n'
    adc.write_text(replace(adc.read_text(), anchor, '''// The Flash writer has masked dispatch. The ADC callback rebuilds
// waketime from this separate sample epoch at the end of each burst.
void
inventure_adc_rebase_timer(struct timer *timer, uint32_t elapsed)
{
    if (timer->func == analog_in_event) {
        struct analog_in *a = container_of(timer, struct analog_in, timer);
        a->next_begin_time += elapsed;
    }
}

''' + anchor))
    scheduler = root/'src/sched.c'
    text = replace(scheduler.read_text(), 'void sched_inventure_flash_rebase(uint32_t started) {',
                   '''extern void inventure_adc_rebase_timer(struct timer *timer, uint32_t elapsed);
DECL_CONSTANT("INVENTURE_NVM_TIMER_RESUME_ABI", 1);
void sched_inventure_flash_rebase(uint32_t started) {''')
    text = replace(text, '        t->waketime+=elapsed;', '''        t->waketime+=elapsed;
        inventure_adc_rebase_timer(t, elapsed);''')
    scheduler.write_text(replace(text, '    }\n    timer_kick();\n}\n', '''    }
    // As on M300, consume the forced IRQ with the scheduler's no-op.
    // The first real callback must wait for its adjusted deadline.
    if (SchedStatus.timer_list != &deleted_timer) {
        deleted_timer.next = SchedStatus.timer_list;
        SchedStatus.timer_list = &deleted_timer;
    }
    deleted_timer.waketime = timer_read_time();
    timer_kick();
}
'''))


def patch_temperature_adc(root):
    adc = root/'src/stm32/adc.c'
    text = replace(adc.read_text(), '''    if (pin == ADC_TEMPERATURE_PIN) {
#if CONFIG_MACH_STM32F401''', '''    if (pin == ADC_TEMPERATURE_PIN) {
#if CONFIG_MACH_STM32F207
        // ADC1_IN16 needs >= 10 us of acquisition (DS6329, Table 69).
        // 480 cycles at 30 MHz give 16 us. Preserve the other ADC channels.
        adc->SMPR1 |= ADC_SMPR1_SMP16;
        ADC123_COMMON->CCR |= ADC_CCR_TSVREFE;
#elif CONFIG_MACH_STM32F401''')
    adc.write_text(text + '''
#if CONFIG_MACH_STM32F207
DECL_CONSTANT("INVENTURE_MCU_TEMPERATURE_ABI", 1);
#endif
''')


def install_panel_controls(source):
    panel = source/'inventure_panel.c'
    text = replace(panel.read_text(), 'static uint8_t sleep_light_active, sleep_light_saved;',
                   'static uint8_t sleep_light_active;')
    start = text.index('static void rgb_raw(unsigned mask)')
    tail = 'DECL_COMMAND(command_inventure_rgb,"inventure_rgb mask=%c");'
    end = text.index(tail, start) + len(tail)
    panel.write_text(text[:start]+'#include "inventure_rgb_pwm.inc"'+text[end:])
    for name in ('inventure_rgb_pwm.inc', 'inventure_led_breath.h'):
        shutil.copy2(ROOT/'restored/panel_r30'/name, source)
    script = source/'build_thermal_test.py'
    script.write_text(replace(script.read_text(), "'inventure_panel.c',",
                              "'inventure_panel.c', 'inventure_rgb_pwm.inc', 'inventure_led_breath.h',"))


def install_power_led(source):
    panel = source/'inventure_panel.c'
    anchor = '#include "inventure_rgb_pwm.inc"'
    panel.write_text(replace(panel.read_text(), anchor, anchor + '\n#include "inventure_power_led.inc"'))
    shutil.copy2(ROOT/'restored/panel_r30/inventure_power_led.inc', source)
    script = source/'build_thermal_test.py'
    script.write_text(replace(script.read_text(), "'inventure_rgb_pwm.inc',",
                              "'inventure_rgb_pwm.inc', 'inventure_power_led.inc',"))


def install_native_z_uart(source):
    """Let USART6 preempt the native Z sensor checks, as in the R27 sampler."""
    path = source/'inventure_z_home.inc'
    text = path.read_text()
    signature = (
        'static uint8_t zh_native_guard_ok(uint32_t now, uint32_t owner,'
        ' int16_t min_c, int16_t max_c)'
    )
    original = 'static uint8_t zh_native_guard_ok(uint32_t now,uint32_t owner,int16_t min_c,int16_t max_c)'
    text = replace(text, original, signature.replace(
        'uint8_t zh_native_guard_ok', 'uint8_t noinline zh_native_guard_body'))
    anchor = 'static void zh_guard(uint32_t now) {'
    path.write_text(replace(text, anchor, signature + '''
{
    // A caller inside the R27 sampler is already UART-preemptible.
    if (!__get_PRIMASK())
        return zh_native_guard_body(now, owner, min_c, max_c);

    // Admit priority-0 USART6 only. The guard reads sensors and maintains
    // native_hot_mask; the UART ISR does not dispatch commands or touch it.
    // Restore both masks before evaluating stop actions or changing STEP.
    uint32_t priority = __get_BASEPRI();
    __set_BASEPRI_MAX(1u << (8-__NVIC_PRIO_BITS));
    __ISB();
    irq_enable();
    uint8_t ok = zh_native_guard_body(now, owner, min_c, max_c);
    irq_disable();
    __set_BASEPRI(priority);
    __ISB();
    return ok;
}
DECL_CONSTANT("INVENTURE_NATIVE_Z_UART_WINDOW_ABI", 1);

''' + anchor))
