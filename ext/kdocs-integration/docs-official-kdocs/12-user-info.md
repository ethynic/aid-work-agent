# 获取用户信息 | 金山文档开放平台

来源: docs-raw/k_12-user-basic.html



主题
目录回到顶部本页内容

# 获取用户信息 #

获取授权用户的 id，昵称，头像等信息

## 基本信息 #

请求方法：`GET`

请求路径：`/api/v1/openapi/user/basic`

请求主机：`developer.kdocs.cn`

## 限流频次 #

[TABLE]
| 应用类型 | 限额 |  |
| 测试应用 | 10,000 次/天 |  |
| 正式应用 | 1,000,000 次/天 |  |

## 权限范围 #

[TABLE]
| 权限值 | 显示名称 | 权限说明 |  |
| user_basic | 用户基本信息 | 访问用户基本信息 |  |

## Query 参数 #

[TABLE]
| 参数 | 必须 | 类型 | 说明 |  |
| access_token | 是 | string | [访问令牌](/common/authorization/web.html#access_token) |  |

## 返回参数 #

[TABLE]
| 参数 | 类型 | 说明 |  |
| code | integer | 错误码 |  |
| +data | data {} | 响应数据 |  |
| +id | id {} | 用户 ID 信息 |  |
| open_id | string | 用户在一个应用下的唯一标识，详情请参见 [open_id](/server/guide/question.html) |  |
| union_id | string | 用户在一个服务商下的唯一标识，详情请参见 [union_id](/server/guide/question.html) |  |
| nickname | string | 用户名 |  |
| avatar | string | 用户头像地址 |  |

## 示例 #

#### 请求示例 #

Shell
```
curl --request GET \
	--url https://developer.kdocs.cn/api/v1/openapi/user/basic
```
Java
```
OkHttpClient client = new OkHttpClient();

Request request = new Request.Builder()
	.url("https://developer.kdocs.cn/api/v1/openapi/user/basic")
	.get()
	.build();

Response response = client.newCall(request).execute();
```
Go
```
package main

import (
	"fmt"
	"net/http"
	"io/ioutil"
)

func main() {

	url := "https://developer.kdocs.cn/api/v1/openapi/user/basic"

	req, _ := http.NewRequest("GET", url, nil)

	res, _ := http.DefaultClient.Do(req)

	defer res.Body.Close()
	body, _ := ioutil.ReadAll(res.Body)

	fmt.Println(res)
	fmt.Println(string(body))

}
```
Python
```
import http.client

conn = http.client.HTTPSConnection("developer.kdocs.cn")

conn.request("GET", "/api/v1/openapi/user/basic")

res = conn.getresponse()
data = res.read()

print(data.decode("utf-8"))
```
PHP
```
<?php

$curl = curl_init();

curl_setopt_array($curl, [
	CURLOPT_URL => "https://developer.kdocs.cn/api/v1/openapi/user/basic",
	CURLOPT_RETURNTRANSFER => true,
	CURLOPT_ENCODING => "",
	CURLOPT_MAXREDIRS => 10,
	CURLOPT_TIMEOUT => 30,
	CURLOPT_HTTP_VERSION => CURL_HTTP_VERSION_1_1,
	CURLOPT_CUSTOMREQUEST => "GET",
]);

$response = curl_exec($curl);
$err = curl_error($curl);

curl_close($curl);

if ($err) {
	echo "cURL Error #:" . $err;
} else {
	echo $response;
}
```
JS
```
const data = null;

const xhr = new XMLHttpRequest();
xhr.withCredentials = true;

xhr.addEventListener("readystatechange", function () {
	if (this.readyState === this.DONE) {
		console.log(this.responseText);
	}
});

xhr.open("GET", "https://developer.kdocs.cn/api/v1/openapi/user/basic");

xhr.send(data);
```
Node.js
```
const http = require("https");

const options = {
	"method": "GET",
	"hostname": "developer.kdocs.cn",
	"port": null,
	"path": "/api/v1/openapi/user/basic",
	"headers": {}
};

const req = http.request(options, function (res) {
	const chunks = [];

	res.on("data", function (chunk) {
		chunks.push(chunk);
	});

	res.on("end", function () {
		const body = Buffer.concat(chunks);
		console.log(body.toString());
	});
});

req.end();
```
C
```
CURL *hnd = curl_easy_init();

curl_easy_setopt(hnd, CURLOPT_CUSTOMREQUEST, "GET");
curl_easy_setopt(hnd, CURLOPT_URL, "https://developer.kdocs.cn/api/v1/openapi/user/basic");

CURLcode ret = curl_easy_perform(hnd);
```
C#
```
var client = new RestClient("https://developer.kdocs.cn/api/v1/openapi/user/basic");
var request = new RestRequest(Method.GET);
IRestResponse response = client.Execute(request);
```

#### 返回示例 #

```
{
  "code": 0,
  "data": {
    "id": {
      "open_id": "c_clA7pUx2rhUrVFLfWOLhJicivSiSgDEpy4v0RopRs",
      "union_id": "CrcVtuipxn2iHgJB56IOyJfGBNZSq8KNy369rn7u1Z8"
    },
    "nickname": "11",
    "avatar": "https://imagebucket.test.wpscdn.cn/11"
  }
}
```

## 错误码 #

请参考[错误码说明](./../guide/error.html)

