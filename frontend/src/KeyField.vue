<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref,watch} from "vue"
import {ElMessage} from "element-plus"
const props=defineProps<{modelValue:string,field:string,placeholder:string}>()
const emit=defineEmits<{(e:"update:modelValue",value:string):void}>()
const saved=computed(()=>props.modelValue==="********")
const visible=ref(false)
const waiting=ref(false)
let timer:number|undefined
function hide(){visible.value=false;clearTimeout(timer)}
function hideWhenHidden(){if(document.hidden)hide()}
onMounted(()=>document.addEventListener("visibilitychange",hideWhenHidden))
onBeforeUnmount(()=>{hide();document.removeEventListener("visibilitychange",hideWhenHidden)})
watch(saved,hide)
async function view(){
 if(!saved.value){
   if(visible.value){hide();return}
   visible.value=true
   timer=window.setTimeout(hide,15000)
   return
 }
 if(waiting.value)return
 waiting.value=true
 try{
   const headers={"X-Lumai-View":"desktop"}
   let r=await fetch("/api/config/view-setting",{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify({field:props.field})})
   if(!r.ok)throw new Error()
 }catch{ElMessage.warning("无法打开本机查看窗口，请使用新版路脉桌面程序。")}
 finally{waiting.value=false}
}
</script>
<template>
 <el-input :model-value="modelValue" :type="visible&&!saved?'text':'password'" autocomplete="new-password"
   :placeholder="placeholder" @update:model-value="v=>emit('update:modelValue',v)" @focus="e=>{if(saved)e.target.select()}">
   <template #append>
     <el-button :disabled="!modelValue||waiting" :title="saved?'在本机窗口确认后显示 15 秒':'查看新输入的内容'" @click="view">
       {{waiting?'请确认':visible?'隐藏':'查看'}}
     </el-button>
   </template>
 </el-input>
</template>
