<script setup lang="ts">
const props=defineProps<{scene:number}>()
const id='sky'+props.scene
const url=(key:string)=>'url(#'+id+key+')'
const colors=[
 ['#09275b','#387ec1','#f79777','#ffcc95','#21477d','#102d57','#081936'],
 ['#25305d','#a15e91','#ff966c','#ffedb2','#713e6a','#412b57','#181f41'],
 ['#030e31','#104278','#26a5bf','#befaff','#15517a','#092650','#041532']
][props.scene]
const rand=(i:number)=>Math.abs(Math.sin(i*972.27+props.scene*42.8)*9837)%1
const road=[
 'M-60 212 Q535 291 773 194 T1120 150 Q1265 181 1520 51',
 'M-30 150 Q820 183 1490 146'
][props.scene]
const lower='M430 296 Q700 139 1040 222 T1520 151'
</script>
<template>
<svg viewBox="0 0 1440 232" preserveAspectRatio="none" width="100%" height="100%">
 <defs>
  <linearGradient :id="id+'sky'" x2="0" y2="1">
   <stop v-for="(v,j) in [0,.34,.61,.74,1]" :key="j" :offset="v" :stop-color="colors[j]"/>
  </linearGradient>
  <radialGradient :id="id+'halo'">
   <stop :stop-color="colors[3]" stop-opacity=".84"/><stop offset="1" :stop-color="colors[2]" stop-opacity="0"/>
  </radialGradient>
  <pattern :id="id+'glass'" width="13" height="16" patternUnits="userSpaceOnUse">
   <path d="M0 0h13 M0 8h13" stroke="#93dcff" opacity=".26"/>
   <path d="M1 4h4 M8 4h2 M5 12h6" :stroke="colors[3]" stroke-width="1.6"/>
   <path d="M0 12h2" stroke="#ecfeff" stroke-width="2"/>
  </pattern>
  <linearGradient :id="id+'wall'"><stop :stop-color="colors[4]"/><stop offset=".54" :stop-color="colors[5]"/><stop offset=".55" :stop-color="colors[6]"/></linearGradient>
 </defs>
 <rect width="1440" height="232" :fill="url('sky')"/>
 <g :transform="['translate(872 99)','translate(1050 88)','translate(1170 52)'][scene]">
  <ellipse rx="265" ry="152" :fill="url('halo')"/>
  <circle :r="[27,49,18][scene]" fill="#fff7d9"/>
 </g>
 <circle v-for="i in 68" :key="i" :cx="rand(i)*1440" :cy="rand(i+331)*86" :r=".3+rand(i+128)" fill="white" :opacity="rand(i+456)"/>
 <path v-for="i in 12" :key="'cloud'+i" :d="'M'+rand(i+65)*1440+' '+(28+rand(i+74)*82)+' l'+(100+rand(i)*215)+' -6 l-62 4Z'" fill="#ffeacc" opacity=".43"/>
 <path d="M0 162 L590 86 668 101 719 86 763 102 840 110 900 98 994 121 1100 112 1223 90 1284 107 1380 77 1440 100V232H0Z" :fill="colors[4]" opacity=".47"/>
 <g v-for="i in 76" :key="'far'+i" :transform="'translate('+i*19+' '+(145-rand(i+98)*47)+')'">
  <rect :width="10+rand(i)*26" height="112" :fill="colors[4]" opacity=".84"/>
  <rect width="12" height="70" :fill="url('glass')" opacity=".42"/>
 </g>
 <path d="M0 161H1440V232H0Z" :fill="colors[5]"/>
 <g v-for="i in 33" :key="'b'+i" :transform="'translate('+i*44+' '+(154-rand(i+71)*(scene===0?72:46))+')'">
  <rect x="6" y="-5" width="17" height="7" :fill="colors[5]"/>
  <rect :width="25+rand(i)*31" height="104" :fill="url('wall')"/>
  <rect width="24" height="94" :fill="url('glass')" :opacity=".27+rand(i+5)*.61"/>
  <path d="M0 0h23v73" fill="none" :stroke="colors[3]" opacity=".65"/>
 </g>
 <g v-if="scene!==1" :transform="scene===0?'translate(1088 19)':'translate(858 32)'">
  <path d="M-82 150V52L-46 39V150M-38 150Q-16 56 -33 7Q0 -5 33 7Q16 56 38 150M46 150V68H84V150" :fill="url('wall')" :stroke="colors[3]"/>
  <path d="M-79 146V56L-49 44V146M-34 150Q-14 59 -30 10Q0 1 30 10Q14 59 34 150M49 150V71H81V150" :fill="url('glass')"/>
  <path d="M-30 11Q0 0 30 11M-81 53L-47 41M46 69H84" stroke="#e3ffff" stroke-width="3" fill="none"/>
 </g>
 <g v-if="scene===1">
  <g v-for="x in [812,1250]" :key="x" :transform="'translate('+x+' 0)'">
   <path v-for="i in 12" :key="i" :d="'M0 '+(31+i*6)+' L'+(i*16)+' 158 M0 '+(31+i*6)+' L-'+(i*16)+' 159'" stroke="#ffdeb1" stroke-width="1.25" opacity=".88"/>
   <path d="M-14 232L-3 23H3L14 232Z" fill="#242046" stroke="#fab687" stroke-width="2"/>
   <circle cy="21" r="2" fill="#fff"/>
  </g>
 </g>
 <g v-for="(path,k) in scene===0?[road,lower]:scene===1?[road]:[]" :key="k" fill="none">
  <path :d="path" :stroke="colors[6]" stroke-width="88" transform="translate(0 46)" stroke-dasharray="12 100"/>
  <path :d="path" :stroke="colors[6]" stroke-width="26"/>
  <path :d="path" :stroke="colors[4]" stroke-width="2" transform="translate(0 8)"/>
  <path :d="path" :stroke="colors[3]" stroke-width="1.4" transform="translate(0 -12)"/>
  <g v-for="j in [0,1]" :key="j" :transform="'translate(0 '+(j?-3:-8)+')'" :stroke="j?'#ff7244':'#fff2b8'">
   <path :d="path" stroke-width="5" opacity=".32"/>
   <path :d="path" stroke-width="1.5" opacity=".85"/>
   <path :d="path" stroke-width="3" stroke-dasharray="39 16 6 34 57 25 12 8 4 47" class="stream" :class="{back:j}"/>
  </g>
 </g>
 <path d="M0 198Q570 214 881 221T1440 184V232H0Z" :fill="colors[6]"/>
<g v-if="scene===2" transform="translate(946 141)">
  <path d="M-520 91L-23 0H23L520 91Z" fill="#102442" stroke="#71b7e3" stroke-width="2"/>
  <path d="M-13 0L-330 94M13 0L330 94M-6 0L-170 94M6 0L170 94" stroke="#93c4e7" stroke-dasharray="12 11" stroke-width="1.6"/>
  <path d="M0 0L-10 94H10Z" fill="#041227" stroke="#efb570"/>
  <g v-for="side in [-1,1]" :key="side" :transform="'scale('+side+' 1)'">
    <path d="M22 0L520 90" stroke="#7cc4ff" stroke-width="4"/>
    <path d="M22 -3L520 82" stroke="#c4edff" stroke-width="1.4"/>
    <g v-for="s in [.11,.16,.23,.34,.5,.74,1.06]" :key="s" :transform="'translate('+(22+350*s)+' '+(63*s)+') scale('+s+')'">
      <path d="M0 0V-125Q0 -136 -16 -136H-58" stroke="#6099c6" stroke-width="4" fill="none"/>
      <ellipse cx="-48" cy="-134" rx="56" ry="25" :fill="url('halo')"/>
      <path d="M-63 -135H-34" stroke="#efffff" stroke-width="5" stroke-linecap="round"/>
    </g>
    <g v-for="lane in [1,2,3]" :key="lane" :transform="'translate('+(lane*7-3)+' 0)'">
      <g v-for="n in 4" :key="n" class="car" :class="{away:side===1}" :style="{animationDuration:(8+lane)+'s',animationDelay:-(8+lane)*(n/4+rand(lane+side*13)*.7)+'s'}">
        <g :transform="'translate('+(lane*175-83)+' 96)'">
          <ellipse cy="1" rx="41" ry="6" fill="#020c19"/>
          <path d="M-34 0V-18L-25 -22L-17 -34H17L25 -22L34 -18V0Z" :fill="n%2?'#3475a9':'#94aec7'" stroke="#081932" stroke-width="2"/>
          <path d="M-21 -22L-15 -32H15L21 -22Z" fill="#0a1b37"/>
          <path d="M-29 -11H-15M15 -11H29" :stroke="side===1?'#ff4d36':'#fff6c8'" stroke-width="7" stroke-linecap="round"/>
          <path d="M-29 -11H-15M15 -11H29" :stroke="side===1?'#ff4924':'#fffacc'" opacity=".32" stroke-width="17" stroke-linecap="round"/>
        </g>
      </g>
    </g>
  </g>
</g>
</svg>
</template>
<style scoped>
.stream{animation:flow 2.3s linear infinite}.back{animation-direction:reverse;animation-duration:3.2s}

.car{animation:drive linear infinite;transform-origin:0 0}
.away{animation-direction:reverse}
@keyframes drive{0%{transform:scale(.055);opacity:0}10%{opacity:1}50%{transform:scale(.22)}75%{transform:scale(.45)}100%{transform:scale(1.7)}}
@keyframes flow{to{stroke-dashoffset:-248}}


@media(prefers-reduced-motion:reduce){.stream{animation:none}.car{animation-play-state:paused}}
</style>
