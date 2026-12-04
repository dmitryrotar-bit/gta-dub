#!/usr/bin/env python3
"""Unpack a gta-dub-test-*.json recording into images + a readable timeline.

Usage: python3 analyze_test.py <test.json> [out_dir]

Writes:
  out/zone/NNNNN.jpg      subtitle zone, ~4 per second (name = ms since start)
  out/full/NNNNN.jpg      whole camera view every ~2 s
  out/crops/<id>.jpg      exactly what was sent for recognition
  out/sheet_XX.jpg        contact sheets of the zone frames (needs Pillow, optional)
  out/timeline.txt        every event in order, plus summary and suspected problems
"""
import base64, json, os, sys


def save_data_url(url, path):
    with open(path, 'wb') as f:
        f.write(base64.b64decode(url.split(',', 1)[1]))


def sec(ms):
    return f'{ms / 1000:7.2f}s'


def main():
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(src)[0] + '_report'
    for d in ('zone', 'full', 'crops'):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    data = json.load(open(src, encoding='utf-8'))
    frames, events = data['frames'], data['events']

    for f in frames:
        save_data_url(f['img'], os.path.join(out, 'zone', f"{f['t']:06d}.jpg"))
        if f.get('full'):
            save_data_url(f['full'], os.path.join(out, 'full', f"{f['t']:06d}.jpg"))
    for e in events:
        if e['type'] == 'crop':
            save_data_url(e['img'], os.path.join(out, 'crops', f"{e['id']:04d}.jpg"))

    # text-present segments from the detector's bright-pixel ratio
    thr = 0.002 if data.get('source') == 'camera' else 0.003
    segs, cur = [], None
    for f in frames:
        on = f['ratio'] >= thr
        if on and cur is None:
            cur = [f['t'], f['t']]
        elif on:
            cur[1] = f['t']
        elif cur is not None:
            segs.append(cur); cur = None
    if cur: segs.append(cur)

    lines = []
    st = data['settings']
    lines.append(f"Test {data['started']}  duration {data['durationMs'] / 1000:.0f}s  source={data.get('source')}")
    lines.append(f"models: vision={st.get('vision')} tts={st.get('tts')}/{st.get('ttsModel')} speed={st.get('speed')} "
                 f"interval={st.get('interval')} bright={st.get('bright')} translate={st.get('translate')}")
    if data.get('camera'):
        c = data['camera']; lines.append(f"camera: {c.get('width')}x{c.get('height')} @ {c.get('frameRate')}")
    lines.append(f"region={st.get('region')} zoom={st.get('camZoom')} mirror={st.get('camMirror')} rot={st.get('camRot')}")
    lines.append('')

    crops = {e['id']: e for e in events if e['type'] == 'crop'}
    ocr = {e['id']: e for e in events if e['type'] == 'ocr'}
    plays = [e for e in events if e['type'] == 'play']
    lines.append('SUMMARY')
    lines.append(f"  zone frames: {len(frames)}   text-on segments: {len(segs)}")
    lines.append(f"  sent to recognition: {len(crops)}   answered: {len(ocr)}   errors: "
                 f"{sum(e['type'] == 'ocr-error' for e in events)}   dropped (busy): {sum(e['type'] == 'crop-dropped' for e in events)}")
    dec = {}
    for e in events:
        if e['type'] == 'line': dec[e['decision']] = dec.get(e['decision'], 0) + 1
    lines.append(f"  line decisions: {dec}")
    if ocr:
        ms = sorted(e['ms'] for e in ocr.values() if e.get('ms') is not None)
        if ms: lines.append(f"  recognition ms: min {ms[0]}  median {ms[len(ms) // 2]}  max {ms[-1]}")
    if plays:
        lag = sorted(e['lagMs'] for e in plays); tts = sorted(e['ttsMs'] for e in plays)
        lines.append(f"  total delay ms: min {lag[0]}  median {lag[len(lag) // 2]}  max {lag[-1]}")
        lines.append(f"  voice first-byte ms: median {tts[len(tts) // 2]}   max queue {max(e['queue'] for e in plays)}")
    lines.append(f"  skipped as too old: {sum(e['type'] == 'skip-old' for e in events)}")
    loc = [e for e in events if e['type'] == 'local']
    if loc:
        ms = sorted(e['ms'] for e in loc)
        lines.append(f"  local reads: {len(loc)}  trusted (spoken without GPT): {sum(e['ok'] for e in loc)}  median {ms[len(ms) // 2]}ms")
    said = [e for e in events if e['type'] == 'said']
    if said:
        bad = [e for e in said if e['sim'] < 0.85]
        lines.append(f"  realtime said vs asked: {len(said)} lines, {len(bad)} differ (sim<0.85)")
        for e in bad[:15]: lines.append(f"      asked: {e['text']}\n      said:  {e['said']}")
    lines.append('')

    # segments with no recognition sent while they were visible = likely missed subtitles
    lines.append('TEXT-ON SEGMENTS (start-end, sends inside)')
    for a, b in segs:
        sends = [e['id'] for e in events if e['type'] == 'crop' and a - 300 <= e['t'] <= b + 300]
        flag = '   <-- nothing sent' if not sends and b - a >= 300 else ''
        lines.append(f"  {sec(a)} - {sec(b)}  ({(b - a) / 1000:.1f}s)  crops {sends}{flag}")
    lines.append('')

    lines.append('EVENTS')
    for e in sorted(events, key=lambda e: e['t']):
        t, ty = sec(e['t']), e['type']
        if ty == 'crop':
            lines.append(f"{t}  SEND   crop {e['id']}")
        elif ty == 'ocr':
            lines.append(f"{t}  OCR    crop {e['id']}  {e.get('ms')}ms  -> {json.dumps(e['lines'], ensure_ascii=False)}")
        elif ty == 'line':
            lines.append(f"{t}  LINE   [{e['decision']}] crop {e.get('cropId')}  {e.get('speaker', '')}: {e['text']}")
        elif ty == 'play':
            lines.append(f"{t}  PLAY   {e['who']} ({e['voice']})  delay {e['lagMs']}ms = ocr {e['ocrMs']} + voice {e['ttsMs']} + rest  rate {e['rate']} queue {e['queue']}  | {e['text']}")
        elif ty == 'play-end':
            lines.append(f"{t}  END    {e['text'][:50]}")
        else:
            lines.append(f"{t}  {ty.upper():6} {json.dumps({k: v for k, v in e.items() if k not in ('t', 'type', 'img')}, ensure_ascii=False)}")

    open(os.path.join(out, 'timeline.txt'), 'w', encoding='utf-8').write('\n'.join(lines))

    try:  # contact sheets: 40 zone frames per image with time labels
        from PIL import Image, ImageDraw
        files = sorted(os.listdir(os.path.join(out, 'zone')))
        per = 40
        for k in range(0, len(files), per):
            ims = [Image.open(os.path.join(out, 'zone', n)) for n in files[k:k + per]]
            w = max(i.width for i in ims); h = max(i.height for i in ims) + 16
            sheet = Image.new('RGB', (w * 2, h * ((len(ims) + 1) // 2)), (20, 20, 20))
            d = ImageDraw.Draw(sheet)
            for j, (im, n) in enumerate(zip(ims, files[k:k + per])):
                x, y = (j % 2) * w, (j // 2) * h
                sheet.paste(im, (x, y + 16)); d.text((x + 4, y + 2), f"{int(n[:-4]) / 1000:.2f}s", fill=(255, 220, 90))
            sheet.save(os.path.join(out, f'sheet_{k // per:02d}.jpg'), quality=80)
    except ImportError:
        pass
    print(os.path.join(out, 'timeline.txt'))


if __name__ == '__main__':
    main()
