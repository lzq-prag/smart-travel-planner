<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted, watchEffect } from 'vue'
import { playing } from '../motion'
import { useRouter } from 'vue-router'
import { ArrowRight, ArrowUpRight, CalendarDays, ChevronLeft, ChevronRight, CloudSun, Layers, MapPin, Route, Sparkles, Users, Wallet } from '@lucide/vue'
import { cities, destinations, night, reduced, scenery, startTrip, vReveal } from '../journey'
import FlightLine from '../components/FlightLine.vue'

const router = useRouter()
import LivingScene from '../components/LivingScene.vue'
const postcards = ['鼓浪屿 · 海风','苍山 · 洱海','竹林 · 茶香','古都 · 天坛','长安 · 城墙','古厝 · 海丝','闽江 · 榕荫','椰林 · 白沙']
const scenes = [
  { image: '350100', location: '福州 · 榕城风光' },
  { image: 'slides/350100/lane', location: '福州 · 古厝街巷（AI 意象）' },
  { image: 'fuzhou-night', location: '福州 · 闽江夜色（AI 意象）' },
  { image: 'island', location: '厦门 · 鼓浪屿' },
  { image: 'lake', location: '大理 · 洱海' },
]
const featured = [...destinations].sort((a,b)=>Number(b.code==='350100')-Number(a.code==='350100'))
const postcard = (code: string) => postcards[destinations.findIndex(c=>c.code===code)]
const index = ref(0), paused = ref(false), visible = ref(true)
const hero = ref<HTMLElement>()
let observer: IntersectionObserver | undefined
const scene = computed(() => night.value && index.value === 0
  ? scenes[2]! : night.value && index.value === 3 ? { image:'moon',location:'厦门 · 海上月色' }
    : night.value && index.value === 4 ? {image:'erhai-night',location:'大理 · 洱海月夜'} : scenes[index.value]!)
function advance(step: number) { index.value = (index.value + scenes.length + step) % scenes.length }
onMounted(() => {
  if (hero.value && 'IntersectionObserver' in window) {
    observer = new IntersectionObserver(([entry])=>{visible.value=!!entry?.isIntersecting})
    observer.observe(hero.value)
  }
})
onUnmounted(()=>observer?.disconnect())
watchEffect(cleanup=>{
  if (!playing.value || paused.value || !visible.value) return
  const timer = window.setInterval(()=>advance(1),6500)
  cleanup(()=>clearInterval(timer))
})
const expanded = ref(false)
const form = reactive({ text: '', city: '', date: '', people: '' })
const features = [
  [Layers, '三种旅行节奏', '同时生成省钱、轻松和舒适方案，选出最合心意的一套。'],
  [CloudSun, '天气融入行程', '出发日在预报范围内时，结合天气安排室内外活动。'],
  [Route, '每天都有路线', '在地图上看每天的安排，锁定喜欢的活动，再让 AI 调整其他行程。'],
  [Wallet, '费用一目了然', '按天和类别查看预计花费，把确认的计划分享给同行伙伴。'],
] as const
function plan(city = form.city) {
  void router.push(startTrip({ ...form, city }))
}
function move(event: PointerEvent) {
  const target = event.currentTarget as HTMLElement
  if (event.pointerType !== 'mouse' || reduced()) return
  const bounds = target.getBoundingClientRect()
  const x = (event.clientX - bounds.left) / bounds.width - .5
  const y = (event.clientY - bounds.top) / bounds.height - .5
  target.style.setProperty('--x', String(x))
  target.style.setProperty('--y', String(y))
}
function reset(event: PointerEvent) {
  const target = event.currentTarget as HTMLElement
  target.style.removeProperty('--x')
  target.style.removeProperty('--y')
}
</script>

<template>
  <section ref="hero" class="hero" @pointermove="move" @pointerleave="reset">
    <div class="horizon">
    <div class="vista">
      <LivingScene :src="'/scenery/' + scene.image + '.webp'" />
    </div>
    <div class="mist"></div>
    <div v-if="scene.image === 'moon'" class="moonlight"></div>
    </div>
    <div class="container intro">
      <h1 class="appear">世界很大，出发吧。</h1>
      <p class="appear" style="--i:2">告诉我你的想法，AI 为你定制专属旅程</p>
      <form class="prompt appear" style="--i:4" @submit.prevent="plan()">
        <label class="ask"><Sparkles /><input v-model="form.text" maxlength="2000" aria-label="旅行计划" placeholder="想去哪里？说说你的旅行计划"></label>
        <div class="controls">
          <label><MapPin /><select v-model="form.city" aria-label="目的地">
            <option value="">目的地</option><option v-for="c in cities" :key="c.code" :value="c.code">{{ c.name }}</option>
          </select></label>
          <label class="date"><CalendarDays /><span v-if="!form.date">出发日期</span>
            <input v-model="form.date" type="date" aria-label="出发日期" :class="{ empty: !form.date }">
          </label>
          <label><Users /><select v-model="form.people" aria-label="人数">
            <option value="">人数</option><option v-for="n in 6" :key="n" :value="String(n)">{{ n }} 人</option>
          </select></label>
          <button>开始规划 <ArrowRight /></button>
        </div>
      </form>
      <div class="popular row appear" style="--i:6">热门推荐
        <button v-for="c in featured.slice(0,4)" :key="c.code" @click="plan(c.code)">{{ c.name }}</button>
      </div>
      <div class="location"><FlightLine /><span aria-live="polite">{{ scene.location }}</span></div>
      <div class="switch row">
        <b>0{{ index + 1 }}</b><span>/ 0{{ scenes.length }}</span>
        <button v-if="playing" :aria-label="paused?'继续轮播':'暂停轮播'" @click="paused=!paused">{{ paused?'▶':'Ⅱ' }}</button>
        <button aria-label="上一张风景" @click="advance(-1)"><ChevronLeft /></button>
        <button aria-label="下一张风景" @click="advance(1)"><ChevronRight /></button>
      </div>
    </div>
  </section>
  <div class="discover">
    <section class="container">
      <div class="row spread">
        <h2>探索热门目的地</h2>
        <button class="more" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起' : '查看全部' }} <ArrowRight /></button>
      </div>
      <div class="tiles">
        <div v-for="(c,i) in featured.slice(0, expanded ? 8 : 4)" :key="c.code" v-reveal class="reveal" :style="{ '--i': i%4 }">
          <button class="tile" @pointermove="move" @pointerleave="reset" @click="plan(c.code)">
            <img loading="lazy" :src="scenery(c.code)" :alt="c.name + '风光'"><span>{{ c.name }}<small>{{ postcard(c.code) }}</small></span><ArrowUpRight />
          </button>
        </div>
      </div>
      <h2>从灵感到出发</h2>
      <div class="tiles">
        <article v-for="([icon, title, desc],i) in features" :key="title" v-reveal class="reveal" :style="{ '--i': i }">
          <component :is="icon" /><h3>{{ title }}</h3><p class="muted">{{ desc }}</p>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.hero {isolation:isolate;position:relative;overflow:hidden;color:white}
.horizon {
  position:absolute;inset:0;isolation:isolate;z-index:-1;pointer-events:none;background:#086db3;
  --fade:clamp(104px,15vh,176px);
  mask-image:linear-gradient(to top,transparent,#0002 calc(var(--fade)*.14),#0009 calc(var(--fade)*.4),#000e calc(var(--fade)*.7),black var(--fade));
}
[data-theme=night] .horizon {--fade:clamp(132px,19vh,225px)}

.vista,.horizon::before,.horizon::after,.mist,.moonlight {position:absolute;inset:0;z-index:-1;pointer-events:none}
.vista {inset:-30px -48px;z-index:-3;transform:translate(calc(var(--x,0) * 76px),calc(var(--y,0) * 42px));transition:transform .48s ease-out}
.horizon::before {content:'';background:linear-gradient(180deg,#002f623d,transparent 28%,transparent 62%,#002c5059),linear-gradient(90deg,#00396855,transparent 78%)}
[data-theme=night] .horizon::before {background:linear-gradient(90deg,#00142f80,transparent 76%),linear-gradient(0deg,#00122c77,transparent 40%)}
.horizon::after {content:'';inset:0 -20%;background:radial-gradient(ellipse 24% 14% at 48% 21%,#ffffff29,transparent),radial-gradient(ellipse 16% 4% at 58% 88%,#7fffe641,transparent);animation:drift 14s infinite alternate ease-in-out}
@keyframes drift {from {opacity:.45;transform:translateX(-9%)}to {transform:translateX(9%)}}
.fade-enter-active,.fade-leave-active {transition:opacity .65s}
.fade-enter-from,.fade-leave-to {opacity:0}
.intro {position:relative;min-height:clamp(555px,65svh,850px);padding:calc(var(--bar) + 55px) 0 65px;display:flex;flex-direction:column;align-items:flex-start;justify-content:center}
h1 {font-size:clamp(44px,4.4vw,74px);letter-spacing:.035em;text-shadow:0 4px 24px #0345723d;font-weight:800}
.intro>p {font-size:clamp(18px,1.55vw,25px);letter-spacing:.06em;margin:2px 0 clamp(28px,3vw,48px);text-shadow:0 2px 8px #0232567a}
.prompt {position:relative;background:#ffffffd4;backdrop-filter:blur(24px) saturate(145%);color:#203c56;border:1px solid #fff9;border-radius:24px;padding:8px 24px 18px;width:min(100%,max(680px,69%));box-shadow:0 12px 42px #00457426;transition:box-shadow .3s}
.prompt::after {content:'';pointer-events:none;position:absolute;inset:-2px;border-radius:inherit;padding:2px;background:linear-gradient(110deg,transparent 25%,#76fff2,white,transparent 62%) 0 0/260% 100%;mask:linear-gradient(black,black) content-box,linear-gradient(black,black);mask-composite:exclude;animation:sweep 5s infinite}
.prompt:focus-within {box-shadow:0 0 0 5px #50fff742,0 12px 46px #002c6466}
[data-theme=night] .prompt {background:linear-gradient(120deg,#103958a8,#06193794);color:white;border-color:#9ce3ff73}
.prompt label {display:flex;align-items:center;gap:9px;position:relative;margin:0;font-weight:500;min-width:0}
.prompt label svg {flex:none;color:var(--teal);width:21px}
.prompt .ask {border-bottom:1px solid var(--color-border);margin-bottom:14px;gap:14px}
.ask svg {width:27px!important;height:30px;animation:breathe 3s infinite}
.prompt :is(input,select) {padding:0;border:none;background:transparent;margin:0;box-shadow:none!important;cursor:pointer;outline:none}
.ask input {font-size:clamp(17px,1.3vw,22px);height:65px;cursor:text}
.ask input::placeholder {color:inherit;opacity:.84}
.controls {display:grid;grid-template-columns:1fr 1.28fr .86fr 1.2fr;align-items:center}
.controls label {padding:0 18px;border-left:1px solid var(--color-border);white-space:nowrap;font-size:15px}
.controls label:first-child {padding-left:0;border:none}
.controls label:focus-within {box-shadow:0 2px var(--teal)}
option {background:var(--surface)}
.date input {font-size:14px}
.date .empty {position:absolute;inset:0;opacity:0}
.date input::-webkit-calendar-picker-indicator {position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}
.controls button {border-radius:99px;font-size:18px;min-height:54px;background-image:linear-gradient(105deg,#087ef5,#00bfa6,#087ef5);background-size:200%;box-shadow:0 6px 14px #008aca33;gap:14px}
.popular {margin:12px 0 0 5px;gap:6px;text-shadow:0 1px 5px #043551}
.popular button,.switch button {background:transparent;text-shadow:inherit;font-weight:500;padding:4px 10px}
.popular button:hover,.switch button:hover {background:#ffffff30}
.location {position:absolute;right:6%;top:19%;width:34%;text-align:right;text-shadow:0 1px 6px #002646}
.location span {position:absolute;top:70%;right:0;font-weight:600;background:#04376164;backdrop-filter:blur(5px);border-radius:30px;padding:5px 14px}
.switch {position:absolute;right:0;bottom:36px;background:#06264d87;padding:5px 6px 5px 18px;border-radius:36px;backdrop-filter:blur(12px);box-shadow:0 4px 18px #05234622}
.switch b {font-size:24px}
.switch span {margin-right:10px}
.switch button {border-radius:50%;border-color:#fffd;width:44px;background:#062f5e27;backdrop-filter:blur(8px)}
.vista :deep(.landscape) {animation:zoom 26s ease-in-out alternate infinite}
.tile span {text-align:left}
.tile small {font:500 13px/1.6 system-ui;display:block;max-height:0;opacity:0;transition:.35s}
.tile:is(:hover,:focus-visible) small {max-height:28px;opacity:1}
.tile::after {content:'';position:absolute;inset:0;pointer-events:none;background:radial-gradient(circle at calc(50% + var(--x,0)*100%) calc(50% + var(--y,0)*100%),#ffffff47,transparent 52%);opacity:0;transition:.35s}
.tile:hover::after {opacity:1}
.prompt:focus-within {box-shadow:0 0 0 4px #74ffea77,0 15px 56px #04578f69}
@media(min-width:1000px){article.reveal:not(:last-child)::after{content:'';position:absolute;top:12px;left:48px;right:0;border-top:2px dashed var(--teal);opacity:.4}article.reveal{position:relative}}
.discover {background:radial-gradient(ellipse at 85% 95%,#15d8b229,transparent 56%),linear-gradient(transparent,var(--color-primary-soft));padding:clamp(20px,2vw,36px) 0 80px}
h2 {font-size:clamp(24px,2vw,34px);margin:0}
.tiles {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:clamp(14px,1.7vw,28px);margin-top:22px}
.tiles+h2 {margin-top:55px}
.more {background:none;color:var(--teal);padding-inline:0}
.more:hover {box-shadow:none}
.tile {position:relative;overflow:hidden;width:100%;aspect-ratio:1.42;background:#15649d;isolation:isolate;justify-content:space-between;align-items:flex-end;padding:20px 24px;border:0;border-radius:19px;font-size:clamp(22px,1.8vw,30px);text-shadow:0 1px 5px #0012337a}
.tile::before,.tile img {position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:-2;transition:transform .6s}
.tile::before {content:'';background:linear-gradient(0deg,#041b39aa,transparent 55%);z-index:-1}
.tile svg {opacity:0;transition:opacity .25s}
.tile span,.tile svg {transition:transform .32s,opacity .32s}
.tile svg {transform:translate(-10px,10px)}
.tile:is(:hover,:focus-visible) svg {opacity:1;transform:none}
@media (hover:hover) and (prefers-reduced-motion:no-preference) {
  .tiles .tile {transition:transform .32s ease-out,box-shadow .32s}
  .tiles .tile:is(:hover,:focus-visible) {
    transform:perspective(850px) translateY(-22px) scale(1.09) rotateX(calc(var(--y,0) * -10deg)) rotateY(calc(var(--x,0) * 12deg));
    box-shadow:0 20px 36px -9px #00488466,0 0 0 2px #62deef88
  }
  .tile:is(:hover,:focus-visible) img {transform:scale(1.2)}
  .tile:is(:hover,:focus-visible) span {transform:translateY(-5px)}
}
.mist {
  inset:-5% -8% 45%;background:radial-gradient(ellipse at 30% 32%,#ffffff33,transparent 31%),radial-gradient(ellipse at 80% 70%,#fff2,transparent 31%);
  transform:translate(calc(var(--x,0) * -32px),calc(var(--y,0) * -16px));transition:transform .7s ease-out
}
[data-theme=night] .mist {opacity:.3}
.moonlight {
  inset:45% 30% 0 43%;
  background:repeating-linear-gradient(174deg,transparent 0 13px,#97efff73 14px,transparent 16px 23px);
  mask-image:radial-gradient(ellipse 31% 60%,black,transparent);
  animation:glint 6s ease-in-out infinite alternate;
}
@keyframes glint {from{opacity:.12;transform:translate(4%,0)}to{opacity:.54;transform:translate(-4%,14px)}}
.location {transform:translate(calc(var(--x,0) * -94px),calc(var(--y,0) * -55px));transition:transform .38s ease-out}
[data-theme=night] .discover {background:transparent}
@media(min-width:1600px) {
  .intro {min-height:clamp(680px,36vw,1000px)}
  .prompt {max-width:940px}
  .location {right:4%;top:23%;width:30%}
  .tile {aspect-ratio:1.58}
}
@media(max-width:850px),(prefers-reduced-motion:reduce) {
  .vista,.location,.mist {transform:none}
  .vista {inset:0}
  .moonlight {display:none}
}
@media(max-width:690px) {
  [data-theme=night] .scene {object-position:65% center}
}
article svg {color:var(--teal)}
@media(max-width:1050px) {.location {right:2%;width:30%}.location span {font-size:13px}.prompt {padding-inline:16px}}
@media(max-width:850px) {
  .location {display:none}.intro {padding-top:125px;padding-bottom:105px}.switch {bottom:28px}.horizon,[data-theme=night] .horizon {--fade:94px}
  .tiles {grid-template-columns:repeat(2,minmax(0,1fr))}
  .controls label {padding-inline:10px}
}
@media(max-width:690px) {
  .scene {object-position:68% center}
  .horizon::before {background:linear-gradient(#002d6877,#00336d38)}
  .intro {min-height:650px;padding:125px 0 108px}
  h1 {font-size:clamp(30px,9vw,46px);letter-spacing:0}
  .intro>p {font-size:clamp(14px,3.8vw,18px);letter-spacing:.01em;margin-bottom:40px}
  .prompt {border-radius:19px;padding:6px 14px 15px}
  .controls {grid-template-columns:1fr 1.3fr .76fr;row-gap:14px}
  .controls button {grid-column:1/-1;min-height:48px;font-size:16px}
  .controls label {font-size:14px;padding-inline:7px;gap:3px}
  .controls label:last-of-type {padding-right:0}
  .controls label svg {width:16px}
  .date input {font-size:12px}
  .ask input {height:56px;font-size:16px}
  .prompt .ask {gap:7px;margin-bottom:8px}
  .popular {font-size:14px;margin-left:0;gap:3px}
  .popular button {padding:4px 7px}
  .tile {aspect-ratio:.92;padding:12px 15px}
  .more {font-size:14px}
  h2 {font-size:21px}
  .tiles {margin-top:14px}
}
@media(max-width:425px) {.controls label svg {display:none}.controls label {padding-inline:4px}.date input {font-size:11px}}

html:not([data-theme=night]) .hero {
  background:linear-gradient(90deg,#a7e9ec,#b7f1eb 58%,#cce9ff);
}
html:not([data-theme=night]) .horizon {
  --fade:clamp(185px,26vh,290px);
}
html:not([data-theme=night]) .discover {
  position:relative;
  background:linear-gradient(#ffffff00,#f4fbff 70%),linear-gradient(90deg,#a7e9ec,#b7f1eb 58%,#cce9ff);
}
.tiles>.reveal {position:relative}
.tiles>.reveal:focus-within {z-index:3}
@media (hover:hover) and (pointer:fine) {
  .tiles>.reveal:hover {z-index:4}
  .tiles .tile:hover {box-shadow:0 26px 48px -10px #00488485,0 0 0 3px #85fff8,0 0 28px #2ee7fa80}
}

html:not([data-theme=night]) .discover::before,
html:not([data-theme=night]) .discover::after {
  content:'';position:absolute;pointer-events:none;left:-12%;width:124%;height:110px;
  top:-52px;border-radius:50%;background:linear-gradient(#edffff55,transparent 72%);
  animation:tide 12s ease-in-out infinite alternate;
}
html:not([data-theme=night]) .discover::after {top:-34px;animation-direction:alternate-reverse;animation-duration:18s}
html:not([data-theme=night]) .discover>.container {position:relative;z-index:1;top:-28px}
html:not([data-theme=night]) .discover {overflow-x:clip}
@keyframes tide {from{transform:translate(-7%,0) rotate(-1deg)}to{transform:translate(7%,6px) rotate(1deg)}}
@media(max-width:900px) {
  html:not([data-theme=night]) .discover>.container {top:0}
  html:not([data-theme=night]) .horizon {--fade:125px}
}
html[data-motion="节能"] .tiles .tile:is(:hover,:focus-visible),
html[data-motion="节能"] .tiles .tile:is(:hover,:focus-visible) img {transform:none}
@media(hover:hover) and (pointer:fine){.tile:hover{transform:perspective(850px) rotateX(calc(var(--y,0)*-9deg)) rotateY(calc(var(--x,0)*11deg)) translateY(-9px) scale(1.035)}}
[data-theme=day] .hero{background:linear-gradient(180deg,#176899 0%,#e7f3f6 100%)}.horizon::after{animation-duration:19s}.vista{transition:transform .65s cubic-bezier(.25,.8,.25,1)}
</style>
