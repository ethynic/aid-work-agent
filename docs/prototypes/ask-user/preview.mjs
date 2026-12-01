import { readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const frontend = new URL('../../../frontend/', import.meta.url)
const require = createRequire(new URL('package.json', frontend))
const { parse, compileScript } = require('@vue/compiler-sfc')
const { build } = require('esbuild')
const postcss = require('postcss')
const tailwindcss = require('tailwindcss')
const loadTailwindConfig = require('tailwindcss/loadConfig')
const tailwindConfig = loadTailwindConfig(fileURLToPath(new URL('tailwind.config.js', frontend)))

const output = process.argv[2]
if (!output) throw new Error('Usage: node preview.mjs <output.html>')

const source = await readFile(new URL('web/components/chat/QuestionCard.vue', frontend), 'utf8')

const { descriptor, errors } = parse(source)
if (errors.length) throw new Error(errors.join('\n'))
const component = compileScript(descriptor, { id: 'ask-user-preview', inlineTemplate: true }).content

const option = (key, label, description) => ({ key, label, description })
const form = {
  form_id: 'frm_preview', wait_id: 'wait_preview', title: '确认招聘周报', allow_skip: true,
  questions: [
    { id: 'q1', tag: '周期', prompt: '周报统计哪个时间段？', type: 'single', required: true,
      options: [option('q1o1', '上周自然周', '上周一到上周日'), option('q1o2', '过去 7 天', '从今天往前计算 7 天')] },
    { id: 'q2', tag: '内容', prompt: '周报要包含哪些模块？', type: 'multi', required: true, max_select: 2, allow_custom_text: false,
      options: [option('q2o1', '招聘漏斗', '汇总投递、筛选和面试数据'), option('q2o2', '岗位进展', '按岗位列出当前进度'), option('q2o3', '待跟进事项', '整理下周动作和负责人')] },
    { id: 'q3', tag: '对象', prompt: '这份周报主要给谁看？', type: 'text', required: true, placeholder: '例如：招聘负责人、各岗位用人经理' },
    { id: 'q4', tag: '格式', prompt: '周报用什么格式？', type: 'single', required: true, allow_custom_text: false,
      options: [option('q4o1', '简洁要点', '用分点描述本周进展'), option('q4o2', '表格汇总', '适合横向比较岗位进度')] },
  ],
}

const mockAgent = `
import { ref } from 'vue'
const submission = ref()
const empty = ref()
export function useAgent() {
  return {
    askSubmissionFor: () => submission,
    askSubmissionForControl: () => empty,
    askControlView: () => empty,
    async submitAskAnswers(input) {
      if (submission.value) return
      const mount = document.getElementById('aid-current-ask-card')
      mount.dataset.previewSubmission = input.skip ? 'skip' : 'answers'
      submission.value = { status: 'submitting' }
      await new Promise(resolve => setTimeout(resolve, 160))
      submission.value = { status: 'accepted' }
    },
  }
}`

const workingDir = fileURLToPath(frontend)
const { outputFiles } = await build({
  absWorkingDir: workingDir,
  stdin: {
    contents: `import { createApp } from 'vue'
import QuestionCard from 'question-card-preview'
const mount = document.getElementById('aid-current-ask-card')
const card = { runnerId: 'preview', waitId: 'wait_preview', form: ${JSON.stringify(form)} }
createApp(QuestionCard, { card }).mount(mount)`,
    resolveDir: workingDir,
  },
  write: false,
  bundle: true,
  format: 'iife',
  minify: true,
  define: { 'process.env.NODE_ENV': '"production"' },
  plugins: [{
    name: 'ask-user-preview',
    setup(plugin) {
      plugin.onResolve({ filter: /^question-card-preview$/ }, () => ({ path: 'component', namespace: 'ask-preview' }))
      plugin.onResolve({ filter: /^@\/composables\/useAgent$/ }, () => ({ path: 'agent', namespace: 'ask-preview' }))
      plugin.onResolve({ filter: /^@\/utils\/askForm$/ }, () => ({ path: fileURLToPath(new URL('web/utils/askForm.ts', frontend)) }))
      plugin.onLoad({ filter: /.*/, namespace: 'ask-preview' }, ({ path }) => ({
        contents: path === 'component' ? component : mockAgent,
        loader: 'ts',
        resolveDir: workingDir,
      }))
    },
  }],
})

const webCss = await readFile(new URL('web/style.css', frontend), 'utf8')
const [, siteTokens] = webCss.match(/:root\s*\{([^}]+)\}/)
const { css } = await postcss([tailwindcss({ ...tailwindConfig, content: [{ raw: source, extension: 'vue' }] })])
  .process('@tailwind base; @tailwind utilities;', { from: undefined })

await writeFile(output, `<div id="aid-current-ask-preview" class="viz-dotted-background">
  <div id="aid-current-ask-card"></div>
</div>
<style>
  #aid-current-ask-preview {
    ${siteTokens}
    padding: 12px clamp(10px, 3vw, 24px) 24px;
    color-scheme: light;
    color: var(--text-default);
    font: 14px/1.5 ui-sans-serif, system-ui, sans-serif;
  }
  #aid-current-ask-card { max-width: 592px; margin-inline: auto; background: var(--bg-surface); border-radius: 16px; }
  @scope (#aid-current-ask-preview) {
    ${css}
  }
</style>
<script>
${outputFiles[0].text.replace(/<\/script/gi, '<\\/script')}
</script>
`, 'utf8')
