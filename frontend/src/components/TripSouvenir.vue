<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { Download, Share2, Ticket, X } from '@lucide/vue'
import { api, type Schema } from '../api/client'
import { money } from '../format'
import { scenery } from '../journey'

const props = defineProps<{ revision: Schema['RevisionView']; itinerary: Schema['ItineraryDetail']; city: string }>()
const dialog = ref<HTMLDialogElement>()
const poster = ref(false), ready = ref(false), includeLink = ref(false), busy = ref(false)
const image = ref(''), message = ref('')
let version = 0, expiresTimer: ReturnType<typeof setTimeout> | undefined
let link: Schema['ShareView'] | undefined
const available = ref(false)
function reset() {
  version++
  clearTimeout(expiresTimer)
  if (image.value) URL.revokeObjectURL(image.value)
  image.value = ''
  ready.value = false
  message.value = ''
}
onUnmounted(reset)
function active(item: Schema['ShareView']) {
  return item.status === 'active' && item.revision_id===props.revision.id &&
    item.path?.startsWith('/shared/') && Date.parse(item.expires_at)>Date.now()
}
async function fetchLink() {
  const shares = await api<Schema['ShareView'][]>('/itineraries/'+encodeURIComponent(props.itinerary.id)+'/shares')
  return shares.find(active)
}
async function open() {
  dialog.value?.showModal()
  poster.value = includeLink.value = false
  available.value = false
  await render()
}
async function render() {
  reset()
  const run = version
  busy.value = true
  try {
    link = undefined
    const current = await fetchLink().catch(()=>undefined)
    if (run !== version) return
    available.value = !!current
    if (includeLink.value && !current) {
      includeLink.value = false
      message.value = '无法核实链接有效性，已移除二维码。'
    }
    const choice = includeLink.value ? current : undefined
    const blob = await paint(poster.value,choice?.path)
    if (run !== version) return
    if (choice) {
      if (!active(choice)) { void render(); return }
      link = choice
      const expire = () => {
        const left = Date.parse(choice.expires_at) - Date.now()
        if (left <= 0) void render()
        else expiresTimer = setTimeout(expire, Math.min(left + 50, 2147483647))
      }
      expire()
    }
    image.value = URL.createObjectURL(blob)
    ready.value = true
  } catch {
    if (run === version) message.value='图片生成失败，请稍后重试。'
  } finally { if (run===version) busy.value=false }
}
function save() {
  if (!ready.value) return
  const a = document.createElement('a')
  a.href = image.value
  a.download = poster.value ? '旅行纪念海报.png' : '电子旅行票券.png'
  a.click()
  message.value = '已开始下载 PNG 图片。'
}
async function share() {
  const run = version
  try {
    const file = new File([await (await fetch(image.value)).blob()], '旅行计划.png', {type:'image/png'})
    if (version!==run) return
    if (navigator.canShare?.({files:[file]})) {
      await navigator.share({files:[file]})
      message.value='图片已分享。'
    } else if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
      await navigator.clipboard.write([new ClipboardItem({'image/png':file})])
      message.value='图片已复制，可以粘贴给同行伙伴。'
    } else {
      save()
      message.value='浏览器暂不支持直接分享，已下载图片。'
    }
  } catch (e) {
    if (e instanceof Error && e.name === 'AbortError') return
    message.value='请使用保存图片，再手动分享。'
  }
}
async function send(sharing: boolean) {
  if (!ready.value || busy.value) return
  const run = version
  busy.value = true
  try {
    if (link) {
      const current = await fetchLink().catch(()=>undefined)
      if (version!==run) return
      if (!current || current.path!==link.path) {
        includeLink.value=false
        await render()
        message.value='分享链接已变化或不可用，请检查图片后再操作。'
        return
      }
    }
    if (sharing) await share()
    else save()
  } finally { if (run===version) busy.value=false }
}

async function paint(full: boolean, path?: string|null) {
  const { revision:rev, city, itinerary } = props
  const canvas = document.createElement('canvas')
  const w = canvas.width = 1080, h = canvas.height = full ? 1550 : 1050
  const ctx = canvas.getContext('2d')!
  const cover = new Image()
  cover.src = scenery(itinerary.city_code)
  await cover.decode()
  const ink = '#102b46', muted = '#526d83', accent = '#00776f'
  function text(value:string,x:number,y:number,size:number,color=ink,width=w-x-60,bold=false) {
    ctx.font = (bold ? '700 ' : '400 ') + size + 'px "Microsoft YaHei",sans-serif'
    ctx.fillStyle = color
    let line = value.replace(/\s+/g,' ').trim()
    if (ctx.measureText(line).width>width) {
      while (line.length && ctx.measureText(line+'…').width>width) line=line.slice(0,-1)
      line+='…'
    }
    ctx.fillText(line,x,y)
  }
  ctx.fillStyle='#fff'
  ctx.fillRect(0,0,w,h)
  const height = full ? 700 : 410
  const s = Math.max(w/cover.width,height/cover.height)
  ctx.drawImage(cover,(cover.width-w/s)/2,(cover.height-height/s)/2,w/s,height/s,0,0,w,height)
  const shade = ctx.createLinearGradient(0,0,0,height)
  shade.addColorStop(0,'#002c5280')
  shade.addColorStop(.4,'#002c5210')
  shade.addColorStop(1,'#011b39de')
  ctx.fillStyle=shade
  ctx.fillRect(0,0,w,height)
  text('智能旅游助手',60,78,34,'white',460,true)
  text(full?'旅行纪念海报':'电子旅行票券',800,78,34,'white')
  text(city,60,height-136,100,'white',960,true)
  text(itinerary.title,64,height-55,44,'white')
  ctx.save()
  ctx.translate(914,157)
  ctx.rotate(-.14)
  ctx.strokeStyle='#ffedbf'
  ctx.lineWidth=3
  ctx.setLineDash([7,5])
  ctx.strokeRect(-122,-39,244,78)
  ctx.textAlign='center'
  text(city,0,12,36,'#ffedbf',214,true)
  ctx.restore()
  const items = [
    ['出发日期',rev.request.start_date || '日期待定'],
    ['出行安排',rev.request.days+' 天 · '+rev.request.people+' 人'],
    ['预计费用',money(rev.budget.total_fen)],
  ]
  items.forEach(([label,value],i) => {
    text(label!,60+320*i,height+84,30,muted)
    text(value!,60+320*i,height+148,40,ink,317,true)
  })
  if (full) {
    text('沿途风景',60,962,42,accent,380,true)
    rev.days.slice(0,5).forEach((d,i)=>{
      const highlights = d.activities.filter(a=>a.kind==='attraction')
      text('第 '+d.day_index+' 天',60,1026+55*i,31,muted)
      text((highlights.length ? highlights : d.activities).map(a=>a.title).join('  ·  '),216,1026+55*i,33,ink)
    })
  } else {
    text('行程编号',60,668,30,muted)
    text(itinerary.id,60,724,34,ink,945,true)
  }
  ctx.strokeStyle='#91b5c7'
  ctx.setLineDash([12,12])
  ctx.lineWidth=3
  ctx.beginPath()
  ctx.moveTo(0,h-260)
  ctx.lineTo(w,h-260)
  ctx.stroke()
  ctx.fillStyle='#eef9fd'
  ctx.fillRect(0,h-258,w,258)
  text(full ? '世界很大，出发吧。':'旅行计划纪念票',60,h-164,47,accent,670,true)
  text(full ? (rev.summary || '和同行的人一起，收藏沿途风景。') : '仅供纪念，不作机票或酒店预订凭证。',60,h-100,30,ink,path?665:955)
  if (path) {
    const {default:qr} = await import('qrcode-generator')
    const code=qr(0,'M')
    code.addData(location.origin+path)
    code.make()
    const count=code.getModuleCount(), step=Math.floor(248/(count+8))
    ctx.fillStyle='white'
    ctx.fillRect(782,h-252,248,248)
    ctx.fillStyle='#081e36'
    const x=906-Math.floor(step*count/2), y=h-128-Math.floor(step*count/2)
    for (let r=0;r<count;r++) for (let c=0;c<count;c++) {
      if (code.isDark(r,c)) ctx.fillRect(x+c*step,y+r*step,step,step)
    }
  }
  return new Promise<Blob>((resolve,reject)=>canvas.toBlob(b=>b?resolve(b):reject(),'image/png'))
}
</script>

<template>
  <button class="secondary" @click="open"><Ticket />票券与海报</button>
  <Teleport to="body">
  <dialog ref="dialog" aria-label="旅行纪念" @close="reset">
    <div class="row spread">
      <div class="row">
        <button :disabled="busy" :class="{secondary:poster}" @click="poster=false; render()">电子票券</button>
        <button :disabled="busy" :class="{secondary:!poster}" @click="poster=true; render()">纪念海报</button>
      </div>
      <button aria-label="关闭纪念图片" class="secondary" @click="dialog?.close()"><X /></button>
    </div>
    <img :key="image" v-if="ready" :src="image" :alt="poster?'旅行纪念海报':'电子旅行票券'">
    <p v-else-if="busy" class="skeleton" role="status">正在制作图片…</p>
    <button v-else @click="render">重新生成</button>
    <label v-if="available"><input v-model="includeLink" type="checkbox" :disabled="busy" @change="render">附上分享二维码，扫码者可查看行程</label>
    <p v-else-if="ready" class="muted">未附二维码。如有需要，可先在行程的分享区创建有效链接。</p>
    <div class="row">
      <button :disabled="busy || !ready" @click="send(false)"><Download />保存图片</button>
      <button class="secondary" :disabled="busy || !ready" @click="send(true)"><Share2 />分享图片</button>
    </div>
    <p v-if="message" role="status">{{ message }}</p>
  </dialog>
  </Teleport>
</template>
<style scoped>
dialog {width:min(580px,95vw);padding:clamp(12px,3vw,24px)}
img {display:block;max-height:56dvh;max-width:100%;margin:16px auto;border-radius:16px;box-shadow:0 6px 22px #00345722}
label {display:flex;gap:8px;align-items:center}
p,label {font-size:14px}
@media(max-width:420px) {button {padding:8px 10px;font-size:14px}}
img{transform-origin:top;animation:unfold .6s cubic-bezier(.16,.7,.3,1) backwards}
@keyframes unfold{from{opacity:0;transform:perspective(950px) rotateX(-24deg) scale(.93)}}
@media print{
:global(body:has(dialog[open][aria-label="旅行纪念"] img) #app){display:none!important}
dialog[open]:has(img){display:block!important;position:fixed;inset:0;width:100%;height:100%;max-width:none;max-height:none;background:white}dialog>*:not(img){display:none!important}dialog::backdrop{background:white}dialog img{max-height:94vh;animation:none;box-shadow:none}}
</style>
