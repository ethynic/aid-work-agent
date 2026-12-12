#!/usr/bin/env node
import { runCli } from './main.js'

runCli(process.argv.slice(2)).catch(() => {
  console.error('智联 CLI 启动失败，请检查依赖和版本')
  process.exitCode = 1
})
