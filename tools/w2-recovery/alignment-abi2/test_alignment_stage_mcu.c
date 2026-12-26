// Included after the actual register-harness helpers in test_z_home.c.
static void temperatures(unsigned t0_adc, unsigned t1_adc)
{
    mock_probe_adc[0] = t0_adc;
    mock_probe_adc[1] = t1_adc;
    z_home_adc();
}

// Replay the best-release and miss counters captured at cycles 45, 330 and
// 512. The individual contacts between reports and the continuation are synthetic.
static void settling_probe(unsigned tool, unsigned token, unsigned expected_status)
{
    static const struct { unsigned first_cycle; int release; } heights[] = {
        {1, 541}, {40, 540}, {150, 538}, {238, 536}, {390, 535}, {444, 534}
    };
    unsigned index = 0;
    nozzle_test(1, OWNER, token, ZH_MAX_SPAN, 4000, 201);
    assert(zh.active && !nozzle_z_reply.reject);
    uint32_t renewed = mock_now;
    while(zh.active) {
        unsigned cycle = zh.cycles+1;
        if(index+1 < ARRAY_SIZE(heights) && cycle == heights[index+1].first_cycle)
            index++;
        int release = heights[index].release;
        switch(zh.phase) {
        case ZH_START_UP: case ZH_SEEK: contact(zh.net >= release+1); break;
        case ZH_START_DOWN: case ZH_RELEASE: contact(zh.net > release); break;
        default: contact(0); break;
        }
        step_timer();
        if(zh.cycles == 45) assert(zh.best == 540 && zh.misses == 5);
        if(zh.cycles == 330) assert(zh.best == 536 && zh.misses == 92);
        if(zh.cycles == 512) assert(zh.best == 534 && zh.misses == 68);
        assert(zh.cycles <= 645);
        if(zh.active && (uint32_t)(mock_now-renewed) >= MS(200)) {
            factory_lease(2, tool, IVT_STOP, fs.sequence+1);
            assert(!factory_reply[3]);
            renewed = mock_now;
        }
    }
    nozzle_test_terminal(tool, token, expected_status);
    if(expected_status == ZH_DONE)
        assert(zh.cycles == 645 && zh.misses == 201 && zh.best == 534 && zh.net == zh.best);
    else
        assert(zh.cycles == 512 && zh.misses == 68 && !fs.active);
}

int main(void)
{
    assert(original_tests() == 0);
    dual_nozzle_reset(6);
    temperatures(1250, 1000);
    assert(!zh_service_guard_ok(mock_now, OWNER, 0));
    factory_lease(11, 0, IVT_STOP, 0);
    assert(factory_reply[3] && !fs.oem_alignment);

    temperatures(1427, 1427);
    settling_probe(0, TOKEN+8, ZH_TIME);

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
    temperatures(166, 1250);
    settling_probe(1, TOKEN+8, ZH_DONE);
    nozzle_test(1, OWNER, TOKEN+9, ZH_MAX_SPAN, 4000, 201);
    assert(zh.active && !nozzle_z_reply.reject);
    zh.elapsed_ticks = ZH_MAX_TICKS;
    step_timer();
    nozzle_test_terminal(1, TOKEN+9, ZH_TIME);
    assert(!fs.active);
    puts("PASS field T1 release counters, OEM finish at 645, legacy stop at 512, independent timeout");
    puts("PASS OEM alignment staged probe, ordinary lease isolation and cold extrusion refusal");
    return 0;
}
