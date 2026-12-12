// 从仓库根目录运行 node docs/prototypes/web-chat-progress/preview.mjs
import { readFile, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { join, dirname } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const root = join(here, '../../../frontend')
const require = createRequire(join(root, 'package.json'))
const { parse, compileScript } = require('@vue/compiler-sfc')
const tailwind = require('tailwindcss')
const config = require('tailwindcss/loadConfig')(join(root, 'tailwind.config.js'))
const raw = [await readFile(join(root, 'web/variants/button.ts'), 'utf8')]
const { outputFiles } = await require('esbuild').build({
  absWorkingDir: root, write: false, minify: true, bundle: true, format: 'iife',
  define: { 'process.env.NODE_ENV': '"production"', 'import.meta.env.VITE_API_BASE_URL': '""',
    __VUE_I18N_FULL_INSTALL__: 'false', __VUE_I18N_LEGACY_API__: 'false', __INTLIFY_PROD_DEVTOOLS__: 'false' },
  alias: { '@': join(root, 'web'), '@/composables/useAgent': join(here, 'answers.js') },
  stdin: { resolveDir: here, contents: `
    import {createApp} from 'vue'
    import {createI18n} from 'vue-i18n'
    import chat from '@/i18n/locales/zh-CN/chat'
    import App from './App.vue'
    createApp(App).use(createI18n({legacy:false,locale:'zh-CN',messages:{'zh-CN':{chat}}})).mount('#app')
  `},
  nodePaths: [join(root, 'node_modules')],
  plugins: [{ name:'preview', setup(build) {
    build.onLoad({filter:/\.vue$/}, async ({path}) => {
      const src = await readFile(path,'utf8')
      raw.push(src)
      const {descriptor} = parse(src,{filename:path})
      return {contents:compileScript(descriptor,{id:'preview',inlineTemplate:true,isProd:true}).content,loader:'ts'}
    })
  }}],
})
const tokens = (await readFile(join(root,'web/style.css'),'utf8')).match(/:root\s*\{[^}]+\}/)[0].replace(/[ \t]+$/gm,'')
const {css} = await require('postcss')([tailwind({...config,content:raw.map(raw=>({raw,extension:'vue'}))})])
  .process('@tailwind base; @tailwind utilities;', {from:undefined})
await writeFile(join(here,'index.html'), `<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>会话执行过程 · 交互设计稿</title><style>${tokens}\n${css}\n${await readFile(join(here,'preview.css'),'utf8')}</style>
</head><body><div id="app"></div><script>${outputFiles[0].text.replace(/<\/script/gi,'<\\/script')}</script></body></html>\n`)
