<script setup>
defineProps({name:String})
const paths = {
  back:'M15 6l-6 6 6 6', next:'M9 6l6 6-6 6', down:'M6 9l6 6 6-6',
  check:'M5 12l4 4L19 6', play:'M7 4l13 8-13 8z', pause:'M8 5v14M16 5v14',
  phone:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2M11 19h2',
  screen:'M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2M12 18v3M8 21h8',
  menu:'M4 6h16M4 12h16M4 18h16',wait:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
  warn:'M12 3L2 21h20zM12 10v4m0 3v.2',stop:'M6 6h12v12H6z',arrow:'M12 19V5m-6 6 6-6 6 6',
  retry:'M3 10a9 9 0 1 1 2 8M3 4v6h6',close:'M6 6l12 12M6 18L18 6',
  clip:'M19 12l-8 8a6 6 0 0 1-8-8l9-9a4 4 0 1 1 6 6l-9 9a2 2 0 1 1-3-3l8-8',
  grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  eye:'M2 12q10-16 20 0-10 16-20 0M15 12a3 3 0 1 0-6 0 3 3 0 1 0 6 0',
  chat:'M4 3h16q2 0 2 2v12q0 2-2 2H9l-6 3V5q0-2 1-2M8 9h9M8 13h6',
  steps:'M3 6l2 2 4-5M12 6h9M3 14l2 2 4-5M12 14h9M12 20h6'
}
</script>
<template><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true"><path :d="paths[name]"/></svg></template>
