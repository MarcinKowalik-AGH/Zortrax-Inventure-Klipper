// Included after the actual register-harness helpers in test_z_home.c.
static void temperatures(unsigned t0_adc, unsigned t1_adc)
{
    mock_probe_adc[0] = t0_adc;
    mock_probe_adc[1] = t1_adc;
    z_home_adc();
}

int main(void)
{
    assert(original_tests() == 0);
    dual_nozzle_reset(6);
    temperatures(1250, 1000);
    assert(!zh_service_guard_ok(mock_now, OWNER, 0));
    factory_lease(11, 0, IVT_STOP, 0);
    assert(factory_reply[3] && !fs.oem_alignment);

    control_reset(1000);
    memset(&zh, 0, sizeof(zh));
    temperatures(166, 166);
    factory_lease(11, 0, IVT_STOP, 0);
    assert(!factory_reply[3] && fs.active && fs.oem_alignment && fs.nozzle_xy);
    GPIOE->ODR |= BIT(10);
    factory_lease(6, 0, IVT_STOP, 0);
    assert(factory_reply[3] && fs.oem_alignment);
    temperatures(1250, 1000);
    assert(zh_service_guard_ok(mock_now, OWNER, 0));
    assert(!zh_service_guard_ok(mock_now, OWNER + 1, 0));
    assert(!zh_service_guard_ok(mock_now, OWNER, 1));
    GPIOE->ODR &= ~BIT(10);
    assert(!zh_service_guard_ok(mock_now, OWNER, 0));
    GPIOE->ODR |= BIT(10);
    temperatures(1190, 1000);
    assert(!zh_service_guard_ok(mock_now, OWNER, 0));
    temperatures(1250, 905);
    assert(!zh_service_guard_ok(mock_now, OWNER, 0));
    temperatures(1250, 1800);
    assert(!zh_service_guard_ok(mock_now, OWNER, 0));
    temperatures(1250, 1000);
    dual_nozzle_finish_probe(0, TOKEN);
    temperatures(1000, 1000);
    assert(nozzle_xy_motion(3, 100, 100, 0, 40, 5000, TOKEN+1) == 5 && !cm.active);
    temperatures(1250, 1250);
    factory_lease(7, 1, IVT_STOP, 1);
    assert(factory_reply[3] && !fs.tool && !fs.xy_switch_sequence);
    motion(1, 0, 0, 0, ZH_MAX_SPAN, 0, 3200, 10, 6000, BIT(2)|BIT(4), BIT(2)|BIT(4), 0, TOKEN+2);
    assert(cm.active);
    uint32_t last = mock_now, seq = 0;
    while(cm.active) {
        motion_tick();
        if((uint32_t)(mock_now-last) >= MS(200)) {
            z_home_adc();
            factory_lease(2, 0, IVT_STOP, ++seq);
            assert(!factory_reply[3]);
            last = mock_now;
        }
    }
    z_home_adc();
    factory_lease(7, 1, IVT_STOP, ++seq);
    assert(!factory_reply[3] && fs.tool == 1 && fs.xy_switch_sequence == seq);
    temperatures(166, 1250);
    assert(zh_service_guard_ok(mock_now, OWNER, 1));
    assert(!zh_service_guard_ok(mock_now+MS(2000), OWNER, 1));
    temperatures(166, 1100);
    assert(!zh_service_guard_ok(mock_now, OWNER, 1));
    puts("PASS OEM alignment staged probe, ordinary lease isolation and cold extrusion refusal");
    return 0;
}
