"""Load the real field configuration and exercise deferred fan-heater lookup."""
from pathlib import Path
import sys
runtime, cfg = map(Path, sys.argv[1:])
sys.path.insert(0,str(runtime/'klippy'))
import klippy
import reactor
loop = reactor.Reactor()
printer = klippy.Printer(loop,None,dict(config_file=str(cfg),debuginput=True,start_reason='startup',software_version='trial'))
try:
    printer._read_config()
    for _,fan in printer.lookup_objects('heater_fan'):
        fan.handle_ready()
        assert printer.lookup_object('extruder1').heater in fan.heaters
    tools = printer.lookup_object('inventure_tools')
    tools.connect()
    assert tools.home.board is tools.board and tools.shared.motion_queue is None
    assert len(set(ex.heater for ex in tools.tools)) == 2
    assert abs(1./tools.shared.stepper.get_step_dist()-960.) < 1e-6
    print('PASS: two native heaters, three cooling mappings, shared E, R30 Home owner')
finally:
    executor = printer.lookup_object('aio_executor',None)
    if executor is not None:
        executor._handle_disconnect()
    loop.finalize()
