# 个人文件下载 | 金山文档开放平台

来源: C:/Users/Ric/WorkBuddy/2026-11-30-16-25-34/kdocs-integration/docs-raw/k_07-example-personal-files.html



主题
目录回到顶部本页内容

# 个人文件下载 #

本示例以 Web 应用为基础，展示了基于金山文档开放平台，如何创建服务商、创建应用、应用授权以及通过 OpenApi 获取用户信息、文档列表，下载个人空间文件的全流程。

## 🚩 开发前准备 #

- [WPS 开发者账号](https://developer.kdocs.cn/guide/access/register_developer.html)
- [创建服务商，并添加一个示例应用](https://developer.kdocs.cn/guide/access/create_application.html)

提示

- 完成开发者账号注册后，可在[个人中心](https://account.wps.cn/usercenter/apps)查看账号信息，此处的开发者账号就是 WPS 账号。
- 创建服务商后，可通过[首页-开发者后台](https://developer.kdocs.cn/admin/servicer)，查看服务商信息，以及添加或管理应用。
- 创建应用后，需要等待应用审核，通过后会生成 APPID 和 APPKEY。请妥善保管您的 APPID 和 APPKEY，由于应用 APPKEY 和获取到的 access_token 安全级别比较高，OpenApi 必须从服务器端调用。

## 🚩 场景分析 #

分析该案例场景，大致分为以下几个步骤：

- OAuth 授权，使用我们已注册应用的 APPID 和 APPKEY 获取授权
- 授权成功后，通过 redirect_uri 返回的 code 参数，请求接口换取 access_token 和 refresh_token。后续调用 OpenApi 接口时，使用 access_token 识别调用者身份
- 服务器端针对需求的 OpenApi，封装成为业务接口。（本示例中用到的接口：获取用户信息、 获取文档列表、下载文件）
- Web 应用或客户端请求包装好的接口，获取用户信息
- 获取个人文档列表
- 获取下载地址，保存文件到本地

## 🚩 接入流程 #

本示例的接入步骤如下：

- 业务前端（本示例为 `demo.kdocs.cn`），首先点击`跳转授权`按钮

- 跳转[授权地址](https://developer.kdocs.cn/h5/auth?app_id=SX20220714PWNHGQ&scope=user_basic,access_personal_files,download_personal_files&redirect_uri=http://demo.kdocs.cn/3rd_login_callback&state=test)

- 授权成功后

- 通过 code，调用 getAccessToken 接口

- 获取用户信息

- 获取到列表

- 点击下载文件

所有流程已完毕。

## 🚩Demo 下载地址 #

示例代码：[下载](/demo.zip)

