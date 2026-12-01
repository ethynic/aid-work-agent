# 获取文档列表 | 金山文档开放平台

来源: docs-raw/k_10-personal-files-list.html



主题
目录回到顶部本页内容

# 获取文档列表 #

从用户我的文档根目录开始，按目录获取个人文档列表，支持翻页、按规则排序

## 基本信息 #

请求方法：`GET`

请求路径：`/api/v1/openapi/personal/files`

请求主机：`developer.kdocs.cn`

## 限流频次 #

[TABLE]
| 应用类型 | 限额 |  |
| 测试应用 | 10,000 次/天 |  |
| 正式应用 | 1,000,000 次/天 |  |

## 权限范围 #

[TABLE]
| 权限值 | 显示名称 | 权限说明 |  |
| access_personal_files | 访问个人文档 | 访问用户个人文档列表 |  |

## Query 参数 #

[TABLE]
| 参数 | 必须 | 类型 | 说明 |  |
| access_token | 是 | string | [访问令牌](/common/authorization/web.html#access_token) |  |
| count | 否 | integer | 获取数量 |  |
| offset | 否 | integer | 偏移量 首次请求不需要，后续请求传递上次请求返回的 next_offset 字段值 |  |
| order | 否 | string | 排序规则 枚举值: asc/desc |  |
| order_by | 否 | string | 排序字段 枚举值:mtime/fname/fsize |  |
| parent_id | 否 | string | 目标目录 ID ，默认为`我的文档` |  |
| filter | 否 | string | 根据响应的 next_filter 回传 (folder | file) |  |

## 返回参数 #

[TABLE]
| 参数 | 类型 | 说明 |  |
| code | integer | 错误码 |  |
| +data | data {} | 响应数据 |  |
| +files | file[] | 文档列表 |  |
| fname | string | 文件名(带后缀) |  |
| fsize | integer | 文件大小，单位为字节（Byte） |  |
| ftype | string | 文件类型 |  |
| fver | integer | 文件版本 |  |
| ctime | integer | 文件创建时间 (纪元秒) |  |
| mtime | integer | 文件最近修改时间 (纪元秒) |  |
| +group | group {} | 群组信息 |  |
| open_id | string | 文档或用户在一个应用下的唯一标识，详情请参见 [open_id](/server/guide/question.html) |  |
| union_id | string | 文档或用户在一个服务商下的唯一标识，详情请参见 [union_id](/server/guide/question.html) |  |
| +parent | parent {} | 父目录信息 |  |
| open_id | string | 文档或用户在一个应用下的唯一标识，详情请参见 [open_id](/server/guide/question.html) |  |
| union_id | string | 文档或用户在一个服务商下的唯一标识，详情请参见 [union_id](/server/guide/question.html) |  |
| +id | id {} | 文档 ID 信息 |  |
| open_id | string | 文档或用户在一个应用下的唯一标识，详情请参见 [open_id](/server/guide/question.html) |  |
| union_id | string | 文档或用户在一个服务商下的唯一标识，详情请参见 [union_id](/server/guide/question.html) |  |
| next_offset | integer | 下次请求的起始偏移量，首次请求不传，后续请求需要携带 |  |
| next_filter | string | 下次请求的文件类型，首次请求不传，后续请求需要携带 |  |

注意

`next_offset` 为 `-1` 表示已无更多数据。

## 示例 #

### 请求示例 #

Shell
```
curl --request GET \
	--url 'https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao'
```
Java
```
OkHttpClient client = new OkHttpClient();

Request request = new Request.Builder()
	.url("https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao")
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

	url := "https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao"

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

conn.request("GET", "/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao")

res = conn.getresponse()
data = res.read()

print(data.decode("utf-8"))
```
PHP
```
<?php

$curl = curl_init();

curl_setopt_array($curl, [
	CURLOPT_URL => "https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao",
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

xhr.open("GET", "https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao");

xhr.send(data);
```
Node.js
```
const http = require("https");

const options = {
	"method": "GET",
	"hostname": "developer.kdocs.cn",
	"port": null,
	"path": "/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao",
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
curl_easy_setopt(hnd, CURLOPT_URL, "https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao");

CURLcode ret = curl_easy_perform(hnd);
```
C#
```
var client = new RestClient("https://developer.kdocs.cn/api/v1/openapi/personal/files?access_token=kvqxrspxjctdojjqdildjhonzwusaquc&count=30&offset=0&order=desc&order_by=mtime&parent_id=wfoKKYzWR2jyxMHCFVuBxReCQMOS_Dri_cZygz7hPao");
var request = new RestRequest(Method.GET);
IRestResponse response = client.Execute(request);
```

### 返回示例 #

```
{
  "code": 0,
  "data": {
    "files": [
      {
        "fname": "演示文稿.pptx",
        "fsize": 24198,
        "ftype": "file",
        "fver": 1,
        "ctime": 1655900501,
        "mtime": 1655900501,
        "group": {
          "open_id": "qZxut3HeQdKMSBREmEkUrR5RXVpXt06eKFDAb9Vr5fQ",
          "union_id": "coGZOv6uftUWkieL9Iq2vh5RXVpXt06eKFDAb9Vr5fQ"
        },
        "parent": {
          "open_id": "qZxut3HeQdKMSBREmEkUrV1TlXCMsuixPplyGU7quuE",
          "union_id": "coGZOv6uftUWkieL9Iq2vl1TlXCMsuixPplyGU7quuE"
        },
        "id": {
          "open_id": "qZxut3HeQdKMSBREmEkUrU5SLObIjr09q2NGRSeaRXY",
          "union_id": "coGZOv6uftUWkieL9Iq2vk5SLObIjr09q2NGRSeaRXY"
        }
      }
    ],
    "next_offset": -1,
    "next_filter": "file"
  }
}
```

## 错误码 #

请参考[错误码说明](./../guide/error.html)

