// Appended to the real Z timer register harness. Only the cycle-512 tuples
// are field data. Build plausible intervening contacts, then a flat tail.
static void replay_t0(int best, int net, unsigned down, unsigned misses)
{
    control_reset(1000);
    memset(&zh, 0, sizeof(zh));
    temperatures(166, 166);
    factory_lease(11, 0, IVT_STOP, 0);
    assert(!factory_reply[3] && fs.active && fs.oem_alignment);
    GPIOE->ODR |= BIT(10);
    temperatures(1250, 1000);
    nozzle_test(1, OWNER, TOKEN+8, ZH_MAX_SPAN, 4000, 201);
    assert(zh.active && !nozzle_z_reply.reject);
    uint32_t renewed = mock_now;
    unsigned last = 512 - misses;
    int seen = 0;
    while (zh.active) {
        unsigned n = zh.cycles+1;
        int release = n<=last ? best + (int)((last-n+119)/120) : net;
        int retreat = (n*down)/512 - ((n-1)*down)/512;
        switch (zh.phase) {
        case ZH_START_UP: case ZH_SEEK: contact(zh.net >= release+retreat); break;
        case ZH_START_DOWN: case ZH_RELEASE: contact(zh.net > release); break;
        default: contact(0); break;
        }
        step_timer();
        if (zh.cycles == 512 && !seen) {
            assert(zh.best == best && zh.net == net && zh.misses == misses);
            assert(zh.down_steps == down && zh.up_steps == down+net);
            seen = 1;
        }
        assert(zh.cycles <= last+201);
        if (zh.active && (uint32_t)(mock_now-renewed) >= MS(200)) {
            factory_lease(2, 0, IVT_STOP, fs.sequence+1);
            assert(!factory_reply[3]);
            renewed = mock_now;
        }
    }
    assert(seen);
    nozzle_test_terminal(0, TOKEN+8, ABI == 2 ? ZH_DONE : ZH_TIME);
    assert(zh.cycles == (ABI == 2 ? last+201 : 512));
    assert(zh.best == best && zh.misses == (ABI == 2 ? 201 : misses));
    if (ABI == 2) assert(zh.net == best);
    printf("PASS ABI %u T0 at 512: best=%d net=%d up=%u down=%u stable=%u -> cycle %u status %u\n",
           ABI, best, net, down+net, down, misses, zh.cycles, zh.status);
}

int main(void)
{
    assert(stage_tests() == 0);
    replay_t0(1398, 1401, 1031, 94);
    replay_t0(1444, 1448, 652, 162);
    replay_t0(1476, 1478, 711, 36);
    return 0;
}
