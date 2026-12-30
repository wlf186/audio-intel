"""Package ten paired fictional excerpts with synchronized playback, local only."""
import csv
import io
import json
import sys
import wave
import zipfile
from pathlib import Path

D = Path('tmp/splab6')
labels = dict(clean='清晰参照', quiet='整体降低 24 dB', mixed='近远混合',mixed_aac='近远混合 · 手机压缩',
              mixed5='后四位 +5 dB',mixed0='后四位 0 dB',all5='全员 +5 dB',all0='全员 0 dB',
              allQuiet='全员 0 dB · 再降低 12 dB',allNeg5='全员 −5 dB')
HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>八人会议试听</title>
<style>
body{font:16px/1.6 system-ui;margin:3vh auto;max-width:780px;padding:16px;background:#f5f6f2;color:#193335}
small{color:#45625c} h1{font-size:27px} button{margin:4px;padding:12px 14px;cursor:pointer;background:white;border:1px solid #bbcfca;color:inherit;font-size:15px;border-radius:9px}
button.on,tr.on{background:#145a50;color:white}
audio,table{width:100%;margin:12px 0}td,th{padding:5px;text-align:center}tr{background:#fff;cursor:pointer}
</style><small>声学实验　/　06　　42 秒 · 8 人 · 单声道</small><h1>同一场对话，十种收音条件</h1>
先用清晰参照调好音量。切换场景时保留时间进度。切回清晰版前请调低音量，避免突然变响。
<p id="tabs"></p><audio controls id="player"></audio><div id="title"></div>
<table><thead><tr><th>时间（秒）</th><th>人物</th><th>人声 dBFS</th><th>信噪比 dB</th></tr></thead><tbody></tbody></table>
<p>点选发言可跳转。人物 1–7 已登记，8 未登记。分档按目标电平，表中为各自有效人声与同期环境噪声的实测比例，未计其他人声。手机版显示压缩前的数值。</p>
<small>虚拟人物，语句为测试截段。房间底噪按公开 AISHELL-4 会议间隙的统计频谱重合成，另加入模拟风声、瞬态碰撞和反射。未混入用户录音。Fu 等，OpenSLR 111，CC BY-SA 4.0。试听包按同一许可提供。https://www.openslr.org/111/ · https://creativecommons.org/licenses/by-sa/4.0/</small>
<script>
const names=LABELS, rows=ROWS, a=document.getElementById('player'), body=document.querySelector('tbody')
let key=''
function change(k){
 const at=a.currentTime, play=!a.paused
 key=k
 for(const b of document.querySelectorAll('button'))b.classList.toggle('on',b.textContent===names[k])
 document.getElementById('title').textContent=names[k]
 a.src=k+'.wav'
 a.onloadedmetadata=()=>{a.currentTime=at;if(play)a.play().catch(()=>{})}
 body.replaceChildren()
 for(const [l,h,s,d,r] of rows[k]){
 const tr=body.insertRow()
 for(const v of [l+'–'+h,s,d,r])tr.insertCell().textContent=v
 tr.onclick=()=>{a.currentTime=l;a.play().catch(()=>{})}
 }
}
a.ontimeupdate=()=>rows[key].forEach(([l,h],i)=>body.rows[i].classList.toggle('on',l<=a.currentTime&&h>a.currentTime))
for(const k in names){const b=document.createElement('button');b.textContent=names[k];b.onclick=()=>change(k);document.getElementById('tabs').append(b)}
change('clean')
</script></html>"""


def package(dest):
    dest.mkdir(exist_ok=True,parents=True)
    rows = {}
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['file','from_s','until_s','person','speech_dbfs','snr_db'])
    with zipfile.ZipFile(dest/'meeting-10.zip','w',zipfile.ZIP_DEFLATED,compresslevel=2) as archive:
        for k in labels:
            src = D/'listen'/f'{k}.wav'
            with wave.open(str(src)) as audio:
                assert (audio.getnframes(),audio.getnchannels(),audio.getframerate())==(42*16000,1,16000)
            archive.write(src,src.name)
            if k in ('mixed','all0','clean'):
                (dest/src.name).write_bytes(src.read_bytes())
            x = json.loads((D/f'4-{k}.json').read_text())
            rows[k] = []
            for (l,h,s),(d,r) in zip(x['turns'],x['active_dbfs_snr'],strict=True):
                if l<42:
                    row = [round(l,3),round(min(42,h),3),int(s)-31,d,r]
                    rows[k].append(row)
                    writer.writerow([src.name,*row])
        archive.writestr('timeline.csv',out.getvalue())
        archive.writestr('index.html',HTML.replace('LABELS',json.dumps(labels)).replace('ROWS',json.dumps(rows)))
    with zipfile.ZipFile(dest/'meeting-10.zip') as z:
        assert z.testzip() is None


if __name__=='__main__':
    package(Path(sys.argv[1]))
