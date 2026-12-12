// 只在离线设计稿内替代问答接口，使用项目本身的 QuestionCard。
import { ref, inject } from 'vue'
export const form = {
  form_id:'quote', wait_id:'quote-wait', title:'确认报价口径',
  questions:[{id:'tax', type:'single', required:true, prompt:'两家供应商报价口径不同，按哪种方式比较？',
    options:[{key:'gross',label:'统一按含税价'},{key:'net',label:'统一按未税价'}],allow_custom_text:false}],
}
export function useAgent(){
  const state = ref()
  const apply = inject('apply')
  return {
    askSubmissionFor:()=>state, askSubmissionForControl:()=>ref(), askControlView:()=>ref({status:'consumed'}),
    async submitAskAnswers({answers}){
      state.value={status:'submitting'}
      await new Promise(resolve=>setTimeout(resolve,400))
      state.value={status:'accepted'}
      await new Promise(resolve=>setTimeout(resolve,600))
      apply(answers)
    },
  }
}
