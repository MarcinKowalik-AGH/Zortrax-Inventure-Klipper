#!/usr/bin/env python3
"""Exercise the compiled production cards with simulated Moonraker updates."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil
import sys
from threading import Thread

from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orange_pi.inventure_oled_preview import encode_frame


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def check_tool_card(page, dashboard):
    page.evaluate('''async url => {
      const app = document.querySelector('#app').__vue__.$root
      const {ToolheadCard} = (await import(url)).default.options.components
      window.toolCommands = []
      window.availableTools = (service, pausedService = false) => {
        const commands = {T0:{help:'Select T0'}, T1:{help:'Select T1'}}
        if (service) commands.INVENTURE_TOOL_MATERIAL = {help:'Open filament service'}
        if (pausedService) commands.INVENTURE_PAUSE_MATERIAL = {help:'Parked filament service'}
        notify('gcode', {commands})
      }
      const send = app.$socket.emit.bind(app.$socket)
      app.$socket.emit = (method, options) => {
        if (method !== 'printer.gcode.script') return send(method, options)
        toolCommands.push(options.params.script)
        return Promise.resolve('ok')
      }
      notify('print_stats', {state:'standby'})
      notify('idle_timeout', {state:'Idle'})
      notify('extruder1', {temperature:25,target:0,can_extrude:false})
      availableTools(true)
      const card = new ToolheadCard({parent:app})
      card.$mount()
      const section = document.createElement('article')
      section.id = 'test-tool'
      section.style.cssText = 'position:relative;z-index:20001;width:620px;background:#28292a'
      section.appendChild(card.$el)
      document.body.prepend(section)
    }''', dashboard)
    tool = page.locator('#test-tool')
    controls = tool.get_by_role('region', name='Inventure filament')
    expect(controls.get_by_role('button')).to_have_count(10)
    expect(tool.locator('.controls-wrapper .v-select')).to_have_count(0)
    expect(tool.get_by_role('button', name='T0', exact=True)).to_have_count(0)
    expect(tool.get_by_role('button', name='T1', exact=True)).to_have_count(0)
    material = controls.locator('.inventure-cassette-name')
    expect(material).to_have_count(0)
    page.evaluate('''() => {
      window.setCassetteTags = (channels, enabled = true) => notify('inventure_rfid', { enabled, channels })
      window.cassetteT0 = {tool:'T0',ready:true,error:null,busy:null,filament_at_inlet:false,loaded_material:null,
        tag:{material:'Z-PETG',color:'Black',uid:'aabbccdd',remaining_mm:15320}}
      window.cassetteT1 = {tool:'T1',ready:true,error:null,busy:null,filament_at_inlet:true,
        tag:{material:'BASF Ultrafuse BVOH',color:'Natural',uid:'11223344',identity_sha256:'old',remaining_mm:9600}}
      cassetteT1.loaded_material = cassetteT1.tag
      setCassetteTags([cassetteT1, cassetteT0])
    }''')
    t0 = controls.get_by_role('group', name='T0', exact=True)
    t1 = controls.get_by_role('group', name='T1', exact=True)
    expect(t0.locator('.inventure-cassette-name')).to_have_text('Z-PETG')
    expect(t0.locator('.inventure-cassette-status')).to_contain_text('Black · RFID AABBCCDD · 15.3 m on tag')
    expect(t0.locator('.inventure-inlet-status')).to_have_text('Inlet empty')
    expect(t1.locator('.inventure-cassette-name')).to_have_text('BASF Ultrafuse BVOH')
    expect(t1.locator('.inventure-inlet-status')).to_have_text('Loaded')
    expect(t1.locator('.inventure-loaded-material')).to_have_text('Loaded material: BASF Ultrafuse BVOH')
    geometry = '''el => [...el.children].map(card => [
      card.getBoundingClientRect().height,
      ...[...card.querySelectorAll('button')].map(button =>
        button.getBoundingClientRect().top - card.getBoundingClientRect().top)
    ])'''
    initial_geometry = controls.evaluate(geometry)
    page.evaluate("""() => {
      const live = {...cassetteT1.tag, stock_state:'pending', effective_remaining_mm:9347.5}
      setCassetteTags([cassetteT0, {...cassetteT1, display:{filament_at_inlet:true,
        loaded_material:live, tag:live, tag_current:false, error:null}}])
    }""")
    expect(t1.locator('.inventure-cassette-status')).to_contain_text('9.35 m remaining')
    expect(t1.locator('.inventure-inlet-status')).to_have_text('Loaded')
    assert controls.evaluate(geometry) == initial_geometry
    page.evaluate("""setCassetteTags([cassetteT0, {...cassetteT1,
      tag:{...cassetteT1.tag, stock_state:'conflict', effective_remaining_mm:null}}])""")
    expect(t1.locator('.inventure-cassette-status')).to_contain_text('Stock unavailable')
    assert controls.evaluate(geometry) == initial_geometry
    page.evaluate("""setCassetteTags([
      {...cassetteT0, ready:false, tag:null, busy:'scan',
        display:{filament_at_inlet:false,loaded_material:null,tag:cassetteT0.tag,tag_current:true,error:null}},
      {...cassetteT1, ready:false, tag:null, filament_at_inlet:null, loaded_material:null, busy:'scan',
        display:{filament_at_inlet:true,loaded_material:cassetteT1.tag,tag:cassetteT1.tag,tag_current:false,error:null}}
    ])""")
    expect(t1.locator('.inventure-inlet-status')).to_have_text('Loaded')
    expect(t1.locator('.inventure-cassette-status')).to_contain_text('9.6 m last read')
    expect(material).to_have_text(['Z-PETG', 'BASF Ultrafuse BVOH'])
    assert controls.evaluate(geometry) == initial_geometry
    page.evaluate("""() => {
      const loaded = {...cassetteT0.tag, identity_sha256:'loaded-t0'}
      window.t0DuringT1Load = {...cassetteT0, ready:false, tag:null,
        display:{filament_at_inlet:true,loaded_material:loaded,tag:null,tag_current:false,error:null}}
      window.t1DuringLoad = {...cassetteT1, ready:false, tag:null, loaded_material:null}
      setCassetteTags([t1DuringLoad, t0DuringT1Load])
    }""")
    expect(t0.locator('.inventure-inlet-status')).to_have_text('Loaded')
    expect(t0.locator('.inventure-cassette-name')).to_have_text('Last RFID read: Z-PETG')
    expect(t0.locator('.inventure-cassette-status')).to_contain_text('Black · RFID AABBCCDD · 15.3 m last read')
    expect(t0.locator('.inventure-loaded-material')).to_have_text('Loaded material: Z-PETG')
    expect(t1.locator('.inventure-cassette-name')).to_have_text('Waiting for RFID')
    expect(t1.locator('.inventure-inlet-status')).to_have_text('Filament at inlet')
    assert controls.evaluate(geometry) == initial_geometry
    page.evaluate("""() => {
      const gap = channel => ({...channel, filament_at_inlet:null, loaded_material:null,
        display:{filament_at_inlet:true,loaded_material:channel.tag,tag:channel.tag,tag_current:true,error:null}})
      setCassetteTags([gap(cassetteT0), gap(cassetteT1)])
    }""")
    expect(controls.locator('.inventure-inlet-status')).to_have_text(['Loaded', 'Loaded'])
    expect(material).to_have_text(['Z-PETG', 'BASF Ultrafuse BVOH'])
    assert controls.evaluate(geometry) == initial_geometry
    page.evaluate("""setCassetteTags([
      {...t0DuringT1Load, display:{...t0DuringT1Load.display,error:'NO_TAG'}},
      t1DuringLoad
    ])""")
    expect(t0.locator('.inventure-cassette-name')).to_have_text('No tag detected')
    expect(t0.locator('.inventure-loaded-material')).to_contain_text('RFID AABBCCDD · 15.3 m last read')
    assert page.evaluate('toolCommands') == []
    page.evaluate("""setCassetteTags([
      {...cassetteT0, ready:false, error:{code:'NO_TAG'}},
      {...cassetteT1, ready:false, error:{code:'MODULE_SELFTEST'}}
    ])""")
    expect(material).to_have_text(['No tag detected', 'RFID unavailable'])
    expect(t0.get_by_text('RFID AABBCCDD', exact=False)).to_have_count(0)
    expect(t1.locator('.inventure-loaded-material')).to_contain_text('Natural · RFID 11223344 · 9.6 m last read')
    page.evaluate("""setCassetteTags([
      {...cassetteT0, ready:false, busy:'scan', tag:null},
      {...cassetteT1, tag:{material:'Z-SUPPORT-PLUS',uid:'11223344',identity_sha256:'new'}}
    ])""")
    expect(material).to_have_text(['Waiting for RFID', 'Z-SUPPORT-PLUS'])
    expect(t1.locator('.inventure-loaded-material')).to_contain_text('Loaded material: BASF Ultrafuse BVOH')
    expect(t1.locator('.inventure-loaded-material')).to_contain_text('9.6 m last read')
    page.evaluate('setCassetteTags([cassetteT0, {...cassetteT1, loaded_material:null}])')
    expect(t1.locator('.inventure-inlet-status')).to_have_text('Filament at inlet')
    expect(t1.locator('.inventure-loaded-material')).to_have_text('Material at inlet: Unknown')
    assert controls.evaluate(geometry) == initial_geometry
    commands = []
    for nozzle in ('T0', 'T1'):
        controls.get_by_role('button', name=f'Select nozzle {nozzle}', exact=True).click()
        commands.append(f'INVENTURE_ZORTRAX OP=OPEN ACTION=select_{nozzle.lower()} PROMPT=1')
        for label, source in (('Cassette', 'CASSETTE'), ('Manual spool', 'EXTERNAL')):
            for action in ('Load', 'Unload'):
                controls.get_by_role('button', name=f'{nozzle} {label} {action}', exact=True).click()
                commands.append(f'INVENTURE_TOOL_MATERIAL TOOL={nozzle} SOURCE={source} ACTION={action.upper()}')
    assert page.evaluate('toolCommands') == commands
    for state in ('printing', 'paused'):
        page.evaluate("state => notify('print_stats', {state})", state)
        expect(controls.locator('button:disabled')).to_have_count(10)
    page.evaluate("availableTools(true, true)")
    expect(controls.locator('button:enabled')).to_have_count(8)
    controls.get_by_role('button', name='T1 Manual spool Unload', exact=True).click()
    assert page.evaluate('toolCommands') == commands + [
        'INVENTURE_TOOL_MATERIAL TOOL=T1 SOURCE=EXTERNAL ACTION=UNLOAD']
    page.evaluate("notify('print_stats', {state:'printing'})")
    expect(controls.locator('button:disabled')).to_have_count(10)
    page.evaluate("notify('print_stats', {state:'standby'})")
    tool.evaluate("el => el.style.width = '290px'")
    assert controls.evaluate('''el => {
      const [first, second] = [...el.children].map(e => e.getBoundingClientRect())
      return first.bottom <= second.top && [...el.querySelectorAll('button')].every(
        b => b.getBoundingClientRect().right <= el.getBoundingClientRect().right)
    }''')
    page.evaluate('setCassetteTags([cassetteT0, cassetteT1], false)')
    expect(material).to_have_count(0)
    page.evaluate('availableTools(false)')
    expect(controls).to_have_count(0)
    expect(tool.locator('.controls-wrapper .v-select')).to_have_count(1)
    for nozzle in ('T0', 'T1'):
        expect(tool.get_by_role('button', name=nozzle, exact=True)).to_be_visible()
    print('PASS compiled Tool card: live T0/T1 RFID, T0 loaded during T1 load, inlet gaps, removal and reader error, eight literal service commands, pause and stock fallback')


def check_nozzle_offsets(page, tune):
    page.evaluate('''() => {
      const app = document.querySelector('#app').__vue__.$root
      const send = app.$socket.emit.bind(app.$socket)
      window.nozzleCommands = []
      app.$socket.emit = (method, options) => {
        if (method !== 'printer.gcode.script') return send(method, options)
        nozzleCommands.push(options.params.script)
        return Promise.resolve('ok')
      }
      window.padRun = {run_id:null, mode:null, phase:'idle', error:null, can_stop:false, carriage_mm:null}
      window.setOffsets = (calibration = {}, state = {}) => notify('inventure_nozzle_offsets', {
        mcu_abi:1, source:'PAD', revision:1, pending:false, error:null, t1_carriage_mm:[-10.95,.451562,1.635287],
        pad_xyz_mm:[-10.95,.451562,1.635287], oem_xy_residual_mm:[.15,-.45], ...state,
        calibration:{busy:false, geometry:[[81.7,68.2,null],[70.8,68.7,null]], pad:padRun,
          xy:{phase:'idle'}, ...calibration}
      })
      setOffsets()
      notify('print_stats', {state:'standby'})
    }''')
    offsets = tune.get_by_label('Inventure nozzle offsets', exact=True)
    expect(offsets).to_contain_text('Active: PAD · Revision 1')
    expect(offsets).to_contain_text('X -10.950 / Y 0.452 / Z 1.635 mm')
    assert page.evaluate('nozzleCommands') == []
    start = offsets.get_by_role('button', name='FULL with empty nozzles')
    expect(start).to_be_enabled()
    start.click()
    expect(page.get_by_text(re.compile(r'^Confirm both nozzles are empty'))).to_be_visible()
    assert page.evaluate('nozzleCommands') == []
    page.get_by_role('button', name='No', exact=True).click()
    assert page.evaluate('nozzleCommands') == []
    start.click()
    page.get_by_role('button', name='Yes', exact=True).click()
    page.wait_for_function('nozzleCommands.length === 1')
    entry = ('INVENTURE_PAD_CALIBRATE ACTION=START MODE=FULL SCAN=SWEEP PREP=EMPTY '
             'ACK=PAD_GEOMETRY_MEASURED T0_PAD_X=81.70 T0_PAD_Y=68.20 T1_PAD_X=70.80 T1_PAD_Y=68.70 '
             'T0_Z_MAX=139.50 T1_Z_MAX=137.95 Z_CLEARANCE_MM=1 EDGE_TOLERANCE_MM=0.1 PROCEDURE_TIMEOUT=3600')
    assert page.evaluate('nozzleCommands') == [entry]
    open_hot = offsets.get_by_role('button', name='FULL with hot cleaning')
    open_hot.click()
    submit_hot = offsets.get_by_role('button', name='Start FULL calibration')
    expect(submit_hot).to_be_enabled()
    submit_hot.click()
    expect(offsets.get_by_text('Required', exact=True)).to_have_count(4)
    assert page.evaluate('nozzleCommands') == [entry]
    for label, value in (('T0 target (°C)', '230'),
                         ('T0 retract (mm)', '25,5'),
                         ('T1 target (°C)', '235'),
                         ('T1 retract (mm)', '35')):
        offsets.get_by_label(label, exact=True).fill(value)
    submit_hot.click()
    expect(page.get_by_text(re.compile(r'^Confirm both nozzles are loaded'))).to_contain_text(
        'T0 230°C / 25,5 mm, T1 235°C / 35 mm')
    page.get_by_role('button', name='No', exact=True).click()
    assert page.evaluate('nozzleCommands') == [entry]
    submit_hot.click()
    page.get_by_role('button', name='Yes', exact=True).click()
    page.wait_for_function('nozzleCommands.length === 2')
    hot_entry = entry.replace('PREP=EMPTY', 'PREP=RETRACT') + (
        ' T0_TARGET=230 T0_RETRACT_MM=25.5 T1_TARGET=235 T1_RETRACT_MM=35')
    page.evaluate("setOffsets({busy:true, pad:{...padRun, mode:'FULL', phase:'running', tool:'T1', can_stop:true}})")
    expect(start).to_be_disabled()
    offsets.get_by_role('button', name='Stop pad calibration').click()
    page.evaluate('''() => {
      window.runId = 'c'.repeat(32)
      setOffsets({pad:{...padRun, run_id:runId, mode:'FULL', phase:'candidate', carriage_mm:[-11,.5,1.6]}})
    }''')
    offsets.get_by_role('button', name='Review / save PAD').click()
    page.get_by_role('button', name='Yes', exact=True).click()
    page.wait_for_function('nozzleCommands.length === 4')
    page.evaluate("setOffsets({}, {pending:true, waiting:'MCU_OFF'})")
    expect(offsets).to_contain_text('MCU save pending')
    expect(offsets.get_by_role('button', name='Use OEM XY')).to_be_disabled()
    page.evaluate('setOffsets()')
    offsets.get_by_role('button', name='Nozzle alignment calibration').click()
    offsets.get_by_role('button', name='Use OEM XY').click()
    page.get_by_role('button', name='Yes', exact=True).click()
    page.wait_for_function('nozzleCommands.length === 6')
    assert page.evaluate('nozzleCommands') == [entry, hot_entry, 'INVENTURE_PAD_CALIBRATE ACTION=STOP',
        f'INVENTURE_PAD_CALIBRATE ACTION=SAVE RUN_ID={"c" * 32} ACK=PAD_RESULT_REVIEWED',
        'INVENTURE_ZORTRAX OP=OPEN ACTION=alignment PROMPT=1',
        'INVENTURE_NOZZLE_OFFSETS ACTION=SELECT SOURCE=OEM']
    page.evaluate("notify('print_stats',{state:'printing'}); notify('idle_timeout',{state:'Printing'})")
    expect(offsets.get_by_role('button', name='Use OEM XY')).to_be_disabled()
    page.evaluate("notify('print_stats',{state:'standby'}); notify('idle_timeout',{state:'Idle'})")
    print('PASS compiled Tune nozzle offsets: empty and hot FULL commands, input and confirmation, stop/save, OEM menu and print lockout')


def check(dist, chromium=None):
    # An upgraded site also keeps older hashed files for already open tabs.
    cache_manifest = (dist/'sw.js').read_text()

    def active_asset(stem, extension):
        matches = set(re.findall(rf'assets/{stem}-[\w-]+\.{extension}\b', cache_manifest))
        assert len(matches) == 1, (stem, extension, matches)
        return './'+matches.pop()

    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=dist))
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            chrome = chromium or shutil.which('chromium') or shutil.which('google-chrome')
            browser = pw.chromium.launch(executable_path=chrome, args=['--no-sandbox'])
            page = browser.new_page(service_workers='block', viewport={'width': 1440, 'height': 1050}, locale='pl-PL')
            page.route_web_socket('**/websocket', lambda ws: None)
            page.goto('http://127.0.0.1:%d' % server.server_port)
            page.wait_for_function("document.querySelector('#app')?.__vue__?.$store")
            dashboard = active_asset('Dashboard', 'js')
            frame = encode_frame(bytes(range(256))*32)
            page.evaluate('''async ([url, image]) => {
              const app = document.querySelector('#app').__vue__.$root
              const {components} = (await import(url)).default.options
              if (app.$i18n.locale !== 'en') throw Error('Unexpected default locale: '+app.$i18n.locale)
              if (components.PrinterStatusCard.options.components.InventureOledPreview) throw Error('OLED in print history')
              if (!components.TemperatureCard.options.components.InventureOledPreview) throw Error('OLED outside Thermals')
              const store = app.$store
              window.notify = (key, payload) => store.commit('printer/setSocketNotify', {key, payload})
              window.probes = []
              window.pendingWaits = new Map()
              window.cursor = 1
              window.remoteFrame = {display:'awake',online:true,sequence:1,source:'host-rendered',format:'indexed4-png',
                width:256,height:64,epoch:'a'.repeat(32), navigation_api:'NAV-EVENT-1',navigation_revision:1,image_base64:image}
              const original = app.$socket.emit.bind(app.$socket)
              app.$socket.emit = (method, options) => {
                if (method === 'printer.inventure.oled_preview.wait') {
                  probes.push(method)
                  if (options.params.navigation_revision !== cursor) return Promise.resolve({changed:true,frame:{...remoteFrame}})
                  return new Promise(resolve => { pendingWaits.set(options.params.client, resolve) })
                }
                if (method === 'printer.inventure.oled_preview.cancel_wait') {
                  probes.push(method); pendingWaits.get(options.params.client)?.({changed:false}); pendingWaits.delete(options.params.client)
                  return Promise.resolve({cancelled:true})
                }
                if (method === 'printer.objects.query') {
                  probes.push(method); return Promise.resolve({status:{inventure_oled_preview:{...remoteFrame}}})
                }
                return original(method,options)
              }
              const socketState = store.state.socket
              socketState.status='ready'
              socketState.acceptingNotifications=true
              store.state.charts.ready=true
              store.state.server.info.klippy_state = 'ready'
              store.state.server.info.klippy_connected = true
              const chamber = 'inventure_chamber chamber'
              const zones = ['heater_generic chamber_l', 'heater_generic chamber_r']
              const t1 = 'heater_generic inventure_t1'
              const keys = ['extruder',t1,...zones]
              const settings = {...store.state.printer.printer.configfile.settings,
                inventure_oled: {}, [chamber]: {max_temp:90},
                extruder: {heater_pin:'inventure_r5:HEATER_T0',max_temp:310,min_temp:0},
                [t1]: {heater_pin:'inventure_r5:HEATER_T1',max_temp:310,min_temp:0}}
              notify('configfile', {settings})
              notify('heaters',{available_heaters:keys,available_sensors:[...keys,chamber]})
              keys.forEach((key,i) => notify(key,{temperature:31+i,target:0,power:0}))
              notify(chamber,{temperature:27.5,left:28,right:32,target:45,power:.25,sensors_valid:true,
                zone_objects:zones,zone_targets:[45,45],split_targets:false})
              notify('inventure_oled_preview', {...remoteFrame})
              window.sent=[]
              const card = new components.TemperatureCard({parent:app})
              card.$mount()
              const section=document.createElement('article')
              section.id='test-thermal'; section.appendChild(card.$el)
              section.style.cssText='position:relative;z-index:20000;width:780px;background:#28292a'
              document.body.prepend(section)
              const findTargets = vm => typeof vm.handleHeaterRowClick === 'function' ? vm :
                vm.$children.map(findTargets).find(Boolean)
              const targets = findTargets(card)
              targets.sendGcode = command => window.sent.push(command)
              window.thermalCard = card
            }''', [dashboard,frame])
            thermal = page.locator('#test-thermal')
            labels = thermal.locator('td.temp-name .legend-item')
            expect(labels).to_have_text(['Extruder 0','Extruder 1','Chamber'])
            row = thermal.locator('tr').filter(has_text='Chamber')
            expect(row).to_contain_text('27.5')
            expect(row).to_contain_text('L 28.0° · R 32.0°')
            target = row.locator('input[type=number]')
            expect(target).to_have_value('45')
            target.fill('40')
            target.press('Enter')
            page.wait_for_function("window.sent.some(c => /^SET_HEATER_TEMPERATURE HEATER=[\x22']?chamber[\x22']? TARGET=40$/.test(c))")
            oled = thermal.get_by_role('region', name='OLED INVENTURE')
            expect(oled).to_be_visible()
            expect(oled.get_by_role('button', name='Set OLED zoom to 2 times')).to_have_attribute('aria-pressed','true')
            canvas = oled.get_by_role('img')
            expect(canvas).to_have_attribute('width','516')
            def first_pixel():
                return canvas.evaluate("c => Array.from(c.getContext('2d').getImageData(2,2,1,1).data).slice(0,3)")
            page.wait_for_function("document.querySelector('#test-thermal canvas.inventure-oled-frame')?.getContext('2d').getImageData(2,2,1,1).data[2] === 16")
            assert first_pixel() == [2,6,16]
            metrics = oled.evaluate("""e => {
              const c=e.querySelector('canvas').getBoundingClientRect(), p=e.getBoundingClientRect()
              const z=[...e.querySelectorAll('button[aria-pressed]')].map(b=>b.getBoundingClientRect())
              const chart=e.closest('article').querySelector('.chart')
              return [Math.abs((c.left+c.right)/2-(p.left+p.right)/2),z.every(b=>b.left>=c.right),
                z[0].top<z[1].top && z[1].top<z[2].top, chart && chart.getBoundingClientRect().bottom <= p.top+2]
            }""")
            assert metrics[0] <= 1 and all(metrics[1:]), metrics
            expect(oled).to_have_attribute('data-navigation','event')
            second = encode_frame(bytes([0xff])*8192)
            page.wait_for_function('pendingWaits.size > 0')
            page.evaluate("""img => {
                window.cursor++; Object.assign(remoteFrame, {navigation_revision:cursor,sequence:cursor,image_base64:img})
                const listeners = [...pendingWaits.values()]; pendingWaits.clear()
                for (const resolve of listeners) resolve({changed:true,frame:{...remoteFrame}})
            }""", second)
            page.wait_for_function("document.querySelector('#test-thermal canvas.inventure-oled-frame')?.getContext('2d').getImageData(2,2,1,1).data[2] === 254")
            assert first_pixel() == [22,161,254]
            oled.get_by_role('button', name='Set OLED zoom to 3 times').click()
            expect(canvas).to_have_attribute('width','772')
            assert page.evaluate("localStorage.getItem('inventure-oled-preview-zoom')") == '3'
            oled.get_by_role('button', name='Hide OLED preview').click()
            expect(canvas).to_have_count(0)
            page.wait_for_function("probes.includes('printer.inventure.oled_preview.cancel_wait')")
            page.evaluate("""() => { window.cursor++; Object.assign(remoteFrame, {display:'off',online:false,
                navigation_revision:cursor,sequence:cursor,image_base64:''}); notify('inventure_oled_preview',{...remoteFrame}) }""")
            oled.get_by_role('button', name='Show OLED preview').click()
            expect(oled).to_contain_text('Display asleep')
            page.evaluate("""() => { window.cursor++; Object.assign(remoteFrame,{display:'offline',sequence:cursor,navigation_revision:cursor});
                notify('inventure_oled_preview',{...remoteFrame}) }""")
            expect(oled).to_contain_text('Display offline')
            tune = active_asset('Tune', 'js')
            page.add_style_tag(url=active_asset('Tune', 'css'))
            page.evaluate("""async url => {
              const app = document.querySelector('#app').__vue__.$root
              const view = (await import(url)).default
              window.testCommands = []
              const card = new view({parent:app})
              card.sendGcode = cmd => testCommands.push(cmd)
              notify('inventure_mcu', {platform_level:{phase:'idle'}})
              const settings = {...app.$store.state.printer.printer.configfile.settings,
                bed_mesh:{}, inventure_mcu:{}, 'gcode_macro inventure_home_xy':{}, 'gcode_macro inventure_home_z':{},
                'gcode_macro inventure_home_all':{}}
              notify('configfile',{settings})
              notify('bed_mesh', {profile_name:'', profiles:{}, mesh_matrix:[], probed_matrix:[]})
              card.$mount()
              const section = document.createElement('article'); section.id = 'test-tune'
              section.appendChild(card.$el); document.body.prepend(section)
              window.testTune = card
            }""", tune)
            tune_view = page.locator('#test-tune')
            five_point = tune_view.get_by_label('Inventure five-point map', exact=True)
            expect(tune_view.get_by_label('Inventure platform leveling', exact=True)).to_have_count(0)
            page.evaluate("""() => {
              notify('toolhead', {homed_axes:'xyz', axis_minimum:[0,0,0], axis_maximum:[150,150,140]})
              notify('motion_report', {live_position:[32,45,5]})
              notify('extruder1', {temperature:48,target:0})
              window.meshState = {busy:false, measured:0, total:5, error:null, points:[], tune:{pads:[], next_pad:null, service:null}}
              notify('inventure_pad_mesh', meshState)
            }""")
            position = five_point.locator('svg.inventure-tune-map')
            marker = position.locator('circle.toolhead')
            expect(marker).to_have_attribute('data-x', '32')
            expect(marker).to_have_attribute('data-y', '105')
            expect(tune_view.get_by_role('row').filter(has_text='Chamber right')).to_contain_text('45.0 °C')
            expect(tune_view).not_to_contain_text('$temperature')
            page.evaluate('''() => {
              notify('toolhead', {axis_maximum:[138,138,140]})
              window.tunePads = [[141.7,15.84375],[21.7,15.84375],[81.7,68.34375],
                [141.7,120.84375],[21.7,120.84375]].map(xy => ({xy, height:.02}))
              notify('inventure_pad_mesh', {...meshState, tune:{pads:tunePads, next_pad:null, service:null}})
            }''')
            expect(position.locator('.contact.measured')).to_have_count(5)
            assert position.evaluate('''svg => {
              const box = svg.querySelector('.contact-layout').getBBox()
              const points = [...svg.querySelectorAll('.contact')].map(dot => [dot.cx.baseVal.value, dot.cy.baseVal.value])
              return points.every(([x,y]) => x > box.x && x < box.x + box.width && y > box.y && y < box.y + box.height) &&
                Math.abs(points[2][0] - box.x - box.width / 2) < 0.001 &&
                Math.abs(points[2][1] - box.y - box.height / 2) < 0.001
            }''')
            page.evaluate("""() => {
              notify('toolhead', {homed_axes:'', axis_maximum:[150,150,140]})
              window.tuneService = {head_xy:[40,153], limits_xy:[-5,0,155,155],
                nozzles:[{actual:193,target:200},{actual:null,target:0}]}
              notify('inventure_mcu', {platform_level:{phase:'measuring', next_point:4, heights_steps:{0:401}}})
              window.liveLevel = {pads:tunePads.map((pad,i) => ({...pad,height:i===0 ? .5 : null})), next_pad:4, service:tuneService}
              notify('inventure_pad_mesh', {...meshState, tune:liveLevel})
            }""")
            expect(five_point.get_by_role('status')).to_contain_text('Measuring platform')
            expect(tune_view).to_contain_text('Five-point platform leveling')
            expect(marker).to_have_attribute('data-x', '40')
            expect(marker).to_have_attribute('data-y', '-16.3125')
            expect(five_point.locator('[aria-current="step"]')).to_have_attribute('data-pad', 'RL')
            expect(five_point).to_contain_text('FR 0.500')
            page.wait_for_function("new DOMMatrix(getComputedStyle(document.querySelector('#test-tune .toolhead')).transform).m41 === 40")
            assert page.evaluate('''async () => {
              const marker = document.querySelector('#test-tune .toolhead')
              notify('inventure_pad_mesh', {tune:{...liveLevel, service:{...tuneService, head_xy:[75,110]}}})
              await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
              return marker === document.querySelector('#test-tune .toolhead') &&
                marker.getAnimations().some(animation => animation.transitionProperty === 'transform')
            }''')
            expect(marker).to_have_attribute('data-x', '75')
            expect(position.locator('.next-pad')).to_have_count(1)
            expect(tune_view.get_by_role('row', name=re.compile(r'^T0 '))).to_contain_text('193.0 °C')
            expect(tune_view.get_by_role('row', name=re.compile(r'^T0 '))).to_contain_text('200.0 °C')
            expect(tune_view.get_by_role('row', name=re.compile(r'^T1 '))).to_contain_text('—')
            page.evaluate("notify('inventure_pad_mesh',{tune:{service:{...tuneService,head_xy:null}}})")
            expect(marker).to_have_count(0)
            assert page.evaluate('testCommands') == []
            page.evaluate('''() => {
              notify('extruder', {temperature:100,target:100})
              notify('extruder1', {temperature:100,target:100})
              window.calibrationTemperatures = (t0, t1, target0, target1) => {
                const service = {head_xy:null, limits_xy:null,
                  nozzles:[{actual:t0,target:target0},{actual:t1,target:target1}]}
                notify('inventure_pad_mesh', {...meshState, tune:{...meshState.tune, service}})
              }
              calibrationTemperatures(229,234,230,235)
            }''')
            t0_row = tune_view.get_by_role('row', name=re.compile(r'^T0 '))
            t1_row = tune_view.get_by_role('row', name=re.compile(r'^T1 '))
            expect(t0_row.get_by_role('cell')).to_have_text(['229.0 °C', '230.0 °C'])
            expect(t1_row.get_by_role('cell')).to_have_text(['234.0 °C', '235.0 °C'])
            page.evaluate('calibrationTemperatures(200,201,100,100)')
            expect(t0_row.get_by_role('cell')).to_have_text(['200.0 °C', '100.0 °C'])
            expect(t1_row.get_by_role('cell')).to_have_text(['201.0 °C', '100.0 °C'])
            print('PASS Tune live XY, SERVICE handoff, pad target, temperatures, and observation without commands')
            page.evaluate("notify('inventure_pad_mesh', meshState)")
            check_nozzle_offsets(page, tune_view)
            page.evaluate("testTune.homeAxes('XY','test-home')")
            page.evaluate("testTune.homeAll()")
            assert page.evaluate('testCommands') == ['INVENTURE_HOME_XY', 'INVENTURE_HOME_ALL']
            page.evaluate("""async url => {
              const app = document.querySelector('#app').__vue__.$root
              const { ToolheadCard } = (await import(url)).default.options.components
              const { Toolhead } = ToolheadCard.options.components
              const controls = new Toolhead.options.components.ToolheadControlCross({ parent: app })
              controls.sendGcode = cmd => testCommands.push(cmd)
              controls.$mount()
              const section = document.createElement('section')
              section.id = 'test-home-buttons'
              section.style.cssText = 'position:relative;z-index:25000;width:780px;background:#28292a'
              section.appendChild(controls.$el)
              document.body.prepend(section)
            }""", dashboard)
            controls = page.locator('#test-home-buttons')
            controls.get_by_role('button', name='Home Z', exact=True).click()
            controls.get_by_role('button', name=re.compile(r'^all$', re.I)).click()
            assert page.evaluate('testCommands.slice(-2)') == ['INVENTURE_HOME_Z', 'INVENTURE_HOME_ALL']
            page.evaluate("notify('inventure_mcu',{platform_level:{phase:'saved', candidate_depth_um:138349,center_error_steps:25}})")
            expect(tune_view).not_to_contain_text('Five-point platform leveling')
            expect(five_point).to_have_count(1)
            page.evaluate("notify('inventure_chamber chamber',{temperature:null,left:null,sensors_valid:false})")
            expect(row.locator('.temp-actual')).to_have_text('-')
            check_tool_card(page, dashboard)
            browser.close()
            print('PASS compiled Fluidd: Thermal card order, both nozzles and chamber, target, centered pixels, zoom toolbar, live navigation before subscription, cancel, sleep, offline, Inventure five-pad Tune view and configured home control')
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('dist', type=Path)
    p.add_argument('--chromium', type=Path, help='Chromium executable when not on the default search path')
    args = p.parse_args()
    check(args.dist.resolve(), args.chromium)
