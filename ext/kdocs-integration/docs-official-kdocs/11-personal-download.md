# 获取文件下载地址 | 金山文档开放平台

来源: docs-raw/k_11-personal-download.html



主题
目录回到顶部本页内容

# 获取文件下载地址 #

获取个人文档的临时下载地址，并携带文件大小，校验和信息

## 基本信息 #

请求方法：`GET`

请求路径：`/api/v1/openapi/personal/files/:file_token/download`

请求主机：`developer.kdocs.cn`

## 限流频次 #

[TABLE]
| 应用类型 | 限额 |  |
| 测试应用 | 500 次/天 |  |
| 正式应用 | 100,000 次/天 |  |

## 权限范围 #

[TABLE]
| 权限值 | 显示名称 | 权限说明 |  |
| download_personal_files | 下载文档 | 下载文档 |  |

## Path 参数 #

[TABLE]
| 参数 | 必须 | 类型 | 说明 |  |
| file_token | 是 | string | [文档 ID](/server/guide/question.html#file_token) |  |

## Query 参数 #

[TABLE]
| 参数 | 必须 | 类型 | 说明 |  |
| access_token | 是 | string | [访问令牌](/common/authorization/web.html#access_token) |  |

## 返回参数 #

[TABLE]
| 参数 | 必须 | 类型 | 说明 |  |
| code | 是 | integer | 错误码 |  |
| +data | 是 | data {} | 响应数据 |  |
| +checksums | 是 | checksums {} | 校验码信息 |  |
| sha1 | 是 | string | sha1 算法生成的字符串 |  |
| fsize | 是 | integer | 文件大小，单位为字节（Byte） |  |
| url | 是 | string | 文件临时下载地址（10 分钟有效期） |  |

## 示例 #

#### 请求示例 #

Shell
```
curl --request GET \
	--url 'https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc'
```
Java
```
OkHttpClient client = new OkHttpClient();

Request request = new Request.Builder()
	.url("https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc")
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

	url := "https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc"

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

conn.request("GET", "/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc")

res = conn.getresponse()
data = res.read()

print(data.decode("utf-8"))
```
PHP
```
<?php

$curl = curl_init();

curl_setopt_array($curl, [
	CURLOPT_URL => "https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc",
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

xhr.open("GET", "https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc");

xhr.send(data);
```
Node.js
```
const http = require("https");

const options = {
	"method": "GET",
	"hostname": "developer.kdocs.cn",
	"port": null,
	"path": "/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc",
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
curl_easy_setopt(hnd, CURLOPT_URL, "https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc");

CURLcode ret = curl_easy_perform(hnd);
```
C#
```
var client = new RestClient("https://developer.kdocs.cn/api/v1/openapi/personal/files/wfoKKYzWR2jyxMHCFVuBxXGszbfEtqUJ1pa5eD4tRLc/download?access_token=kvqxrspxjctdojjqdildjhonzwusaquc");
var request = new RestRequest(Method.GET);
IRestResponse response = client.Execute(request);
```

#### 返回示例 #

```
{
  "code": 0,
  "data": {
    "checksums": {
      "sha1": "debb6a439537c9e3c3e893be60c140e4b5237344"
    },
    "fsize": 24198,
    "url": "https://wpsfile.ks3-cn-beijing.ksyun.com/111"
  }
}
```

## 错误码 #

请参考[错误码说明](./../guide/error.html)

