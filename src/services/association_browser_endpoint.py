"""协会采集专用 CDP 调试浏览器端点常量。

固定用 9333 而非 9222：9222 与 BOSS 简历助手（clients/boss-resume-assistant，
`--remote-debugging-port=9222`）的调试浏览器同端口，同机运行时协会客户端会
借用对方的浏览器。实测多个协会官网在那个浏览器里报 net::ERR_BLOCKED_BY_
CLIENT（干净 Chrome 里同一批网址正常）；采集器在共享 browser context 上
注册的 route guard 也会作用到对方的标签页。
"""

CDP_URL = "http://localhost:9333"
CDP_PORT = 9333
