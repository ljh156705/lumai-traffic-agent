<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from "vue";
import { ArrowLeft, ArrowRight } from "@element-plus/icons-vue";
import Panorama from "./Panorama.vue";
const scenes=[{label:"立交光轨"},{label:"落日长桥"},{label:"夜行主路"}];
const root=ref<HTMLElement>();
const index=ref(0);
const reduce=window.matchMedia("(prefers-reduced-motion: reduce)");
const paused=ref(reduce.matches);
const typing=ref(false);
const inView=ref(false);
const visible=ref(!document.hidden);
const playing=computed(()=>inView.value&&visible.value&&!paused.value&&!typing.value);
let observer:IntersectionObserver;
function visibility(){visible.value=!document.hidden}
function preference(){paused.value=reduce.matches}
function select(i:number){index.value=(i+scenes.length)%scenes.length}
function advance(){if(playing.value)select(index.value+1)}
function focus(e:FocusEvent){typing.value=e.target instanceof HTMLInputElement}
let swipe:number|undefined;
function touch(e:TouchEvent){
  swipe=(e.target as HTMLElement).closest("input,button")?undefined:e.touches[0].clientX;
}
function release(e:TouchEvent){
  if(swipe===undefined)return;
  const dx=e.changedTouches[0].clientX-swipe;
  if(Math.abs(dx)>65)select(index.value+(dx>0?-1:1));
  swipe=undefined;
}
onMounted(()=>{
  observer=new IntersectionObserver(entries=>{inView.value=entries[0].isIntersecting},{threshold:.1});
  observer.observe(root.value!);
  document.addEventListener("visibilitychange",visibility);
  reduce.addEventListener("change",preference);
});
onBeforeUnmount(()=>{
  observer?.disconnect();
  document.removeEventListener("visibilitychange",visibility);
  reduce.removeEventListener("change",preference);
});
</script>

<template>
  <section class="vista" ref="root" aria-label="城市交通场景" aria-roledescription="轮播图"
    :class="{still:!playing}" @focusin="focus" @focusout="typing=false"
    @touchstart.passive="touch" @touchend.passive="release">
    <div class="scenery" aria-hidden="true"><div class="blend">
      <div v-for="(scene,i) in scenes" :key="scene.label" class="frame" :class="{active:i===index}">
        <Panorama :scene="i"/>
      </div>
    </div></div>
    <slot/>
    <div class="switcher" role="group" aria-label="切换场景" @keydown.left.prevent="select(index-1)" @keydown.right.prevent="select(index+1)">
      <span class="sceneName"><span v-for="(scene,i) in scenes" :key="scene.label" :class="{shown:i===index}" :aria-hidden="i!==index">{{scene.label}}</span></span>
      <button aria-label="上一张" @click="select(index-1)"><el-icon><ArrowLeft/></el-icon></button>
      <div class="ticks">
        <button v-for="(scene,i) in scenes" :key="scene.label" :aria-label="'切换到'+scene.label"
          :title="scene.label" :aria-current="i===index?'true':undefined" @click="select(i)">
          <span><i v-if="i===index" @animationend="advance"/></span>
        </button>
      </div>
      <button aria-label="下一张" @click="select(index+1)"><el-icon><ArrowRight/></el-icon></button>
      <button :aria-label="paused?'播放轮播':'暂停轮播'" :title="paused?'播放轮播':'暂停轮播'" @click="paused=!paused">
        <svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true">
          <path v-if="paused" d="M4 2L14 8 4 14Z"/><path v-else d="M3 2h3.5v12H3zM10 2h3.5v12H10z"/>
        </svg>
      </button>
    </div>
  </section>
</template>
<style scoped>
.vista{position:relative;overflow:hidden;isolation:isolate;--interval:11s;--fade:2.6s;box-shadow:0 7px 19px #122b4912}
.scenery,.frame,.scenery:after{position:absolute;inset:0;pointer-events:none}
.scenery{z-index:-1;background:#101f37}
.blend{position:absolute;inset:0;isolation:isolate}
.frame{opacity:0;mix-blend-mode:plus-lighter;transition:opacity var(--fade) cubic-bezier(.42,0,.58,1)}
.still .frame{transition-duration:.85s}
.frame.active{opacity:1}
.frame svg{display:block;width:100%;height:100%}
.still :deep(.stream),.still :deep(.car){animation-play-state:paused}
.scenery:after{content:"";background:linear-gradient(90deg,#091b33fa 0%,#0b203adc 21%,#0c234975 43%,transparent 72%),linear-gradient(0deg,#04162b66,transparent 44%)}
.switcher,.ticks,.switcher button{display:flex;align-items:center}
.switcher{position:absolute;bottom:16px;right:20px;gap:2px;padding:3px 5px 3px 15px;border:1px solid #ffffff38;background:#07182daf;backdrop-filter:blur(13px);border-radius:24px;box-shadow:0 4px 16px #02112424}
.sceneName{font-size:12px;letter-spacing:2px;margin-right:8px;display:grid}.sceneName span{grid-area:1/1;opacity:0;transition:opacity .55s}.sceneName .shown{opacity:1;transition-delay:.55s}
.switcher button{justify-content:center;height:28px;width:28px;border-radius:50%;color:white;padding:0}
.switcher>button:hover{background:#ffffff2b}
.switcher button:focus-visible{outline:2px solid #9af9ff;outline-offset:1px}
.ticks button{width:17px;transition:width .4s}
.ticks button[aria-current]{width:46px}
.ticks span{border-radius:8px;width:calc(100% - 5px);height:4px;background:#ffffff5c;overflow:hidden}
.ticks button:hover span{background:#fff9}
.ticks i{display:block;height:100%;transform-origin:left;background:#89eaff;border-radius:8px;animation:fill var(--interval) linear both}
.still .ticks i{animation-play-state:paused}
.still .ticks button[aria-current] span{background:#89eaff}
@keyframes fill{from{transform:scaleX(0)}to{transform:scaleX(1)}}

@media(max-width:800px){
  .vista{padding:19px 21px 55px;min-height:238px}
  .switcher{bottom:10px;right:14px}
  .scenery:after{background:linear-gradient(90deg,#071932ec,#0c213a93 63%,#04132c38)}
}
@media(max-width:480px){
  .vista{padding:16px 13px 60px;min-height:247px}
  .switcher{left:13px;right:auto}
}
@media(prefers-reduced-motion:reduce){
  .frame,.still .frame,.ticks button,.sceneName span,.sceneName .shown{transition:none}
}
</style>
