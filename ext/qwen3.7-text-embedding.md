> ## Documentation Index
> Fetch the complete documentation index at: https://docs.bailian.console.aliyun.com/llms.txt
> Use this file to discover all available pages before exploring further.

# qwen3.7-text-embedding

> 是通义实验室基于Qwen3.7训练的多语言文本统一向量模型，相较text-embedding-v4版本在文本检索、聚类、分类性能大幅提升；在MTEB多语言、中英、Code检索等评测任务上效果提升20%；支持256~2560维用户自定义向量维度。

<meta property="og:title" content="qwen3.7-text-embedding" />

## 推理服务供应商 <span id="h-490b2834e6" />

`qwen3.7-text-embedding`模型的推理服务供应商为阿里云百炼。

## 模型能力 <span id="h-55c4216db8" />

<Tabs>
  <Tab title="华北2（北京）">
    <table><thead><tr><th>能力项</th><th>支持情况</th><th>能力项</th><th>支持情况</th></tr></thead><tbody><tr><td><p>输入模态</p></td><td><p><strong>Text</strong></p></td><td><p>输出模态</p></td><td><p><strong>Text</strong></p></td></tr><tr><td><p>批量推理</p></td><td><p>支持</p></td><td><p /></td><td><p /></td></tr></tbody></table>
  </Tab>

  <Tab title="新加坡">
    部署范围：国际 / 全球

    <table><thead><tr><th>能力项</th><th>支持情况</th><th>能力项</th><th>支持情况</th></tr></thead><tbody><tr><td><p>输入模态</p></td><td><p><strong>Text</strong></p></td><td><p>输出模态</p></td><td><p><strong>Text</strong></p></td></tr><tr><td><p>批量推理</p></td><td><p>不支持</p></td><td><p /></td><td><p /></td></tr></tbody></table>
  </Tab>
</Tabs>

## 上下文限制 <span id="h-b5329ad381" />

<table><thead><tr><th>参数</th><th>值</th><th>参数</th><th>值</th></tr></thead><tbody><tr><td><p>最大输入长度</p></td><td><p>131072</p></td><td><p>最大输出长度</p></td><td><p>—</p></td></tr><tr><td><p>上下文长度</p></td><td><p>131072</p></td><td /><td /></tr></tbody></table>

## 模型价格 <span id="h-39c82d5b9c" />

本文仅展示模型调用原价，不包含限时优惠等活动信息，请前往[百炼控制台](https://bailian.console.aliyun.com/cn-beijing/model/market)查看活动优惠。

<Tabs>
  <Tab title="华北2（北京）">
    <table><thead><tr><th>计费项</th><th>价格（元）</th><th>单位</th></tr></thead><tbody><tr><td><p>文本输入</p></td><td><p>0.5</p></td><td><p>每百万tokens</p></td></tr><tr><td><p>向量输入（Batch File）</p></td><td><p>0.25</p></td><td><p>每百万tokens</p></td></tr></tbody></table>
  </Tab>

  <Tab title="新加坡">
    部署范围：国际 / 全球

    **国际部署范围**

    <table><thead><tr><th>计费项</th><th>价格（元）</th><th>单位</th></tr></thead><tbody><tr><td><p>文本输入</p></td><td><p>0.525</p></td><td><p>每百万tokens</p></td></tr></tbody></table>

    **全球部署范围**

    <table><thead><tr><th>计费项</th><th>价格（元）</th><th>单位</th></tr></thead><tbody><tr><td><p>文本输入</p></td><td><p>0.5</p></td><td><p>每百万tokens</p></td></tr></tbody></table>
  </Tab>
</Tabs>

## 限流 <span id="h-f5b3234974" />

<Tabs>
  <Tab title="华北2（北京）">
    <table><thead><tr><th>参数</th><th>值</th></tr></thead><tbody><tr><td><p>RPM（每分钟请求数）</p></td><td><p>24000</p></td></tr><tr><td><p>TPM（每分钟tokens）</p></td><td><p>1,000,000</p></td></tr></tbody></table>
  </Tab>

  <Tab title="新加坡">
    部署范围：国际 / 全球

    **国际部署范围**

    <table><thead><tr><th>参数</th><th>值</th></tr></thead><tbody><tr><td><p>RPM（每分钟请求数）</p></td><td><p>2000</p></td></tr><tr><td><p>TPM（每分钟tokens）</p></td><td><p>1,000,000</p></td></tr></tbody></table>

    **全球部署范围**

    <table><thead><tr><th>参数</th><th>值</th></tr></thead><tbody><tr><td><p>RPM（每分钟请求数）</p></td><td><p>2000</p></td></tr><tr><td><p>TPM（每分钟tokens）</p></td><td><p>1,000,000</p></td></tr></tbody></table>
  </Tab>
</Tabs>


> ## Documentation Index
> Fetch the complete documentation index at: https://docs.bailian.console.aliyun.com/llms.txt
> Use this file to discover all available pages before exploring further.

# 向量化（Embedding）

> 向量化模型可将文本、图像、视频等数据转换为数值向量，用于语义搜索、推荐、聚类、分类、异常检测等下游任务。

<meta property="og:title" content="向量化（Embedding）" />

## 准备工作 <span id="5a258c65c3ixb" />

您需要已[获取与配置 API Key](/zh/model-studio/get-api-key)并[配置API Key到环境变量](/zh/model-studio/configure-api-key-through-environment-variables)。如果通过OpenAI SDK或DashScope SDK进行调用，还需要[安装SDK](/zh/model-studio/install-sdk)。

## 获取Embedding <span id="eb8eea2b1cr5n" />

<Tabs>
  <Tab title="文本信息向量">
    调用API时，需在请求中同时指定要向量化的文本内容和所使用的模型名称。

    <Tabs>
      <Tab title="OpenAI兼容接口">
        <CodeGroup dropdown>
          ```python
          import os
          from openai import OpenAI

          input_text = "衣服的质量杠杠的"

          client = OpenAI(
              # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
              # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
              api_key=os.getenv("DASHSCOPE_API_KEY"),
              # 以下是北京地域base-url，如果使用新加坡地域的模型，需要将base_url替换为：https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1
              base_url="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
          )

          completion = client.embeddings.create(
              model="qwen3.7-text-embedding",
              input=input_text
          )

          print(completion.model_dump_json())
          ```

          ```javascript
          const OpenAI = require("openai");

          const openai = new OpenAI({
              // 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：apiKey:'sk-xxx',
              // 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
              apiKey: process.env.DASHSCOPE_API_KEY,
              // 以下是北京地域base-url，如果使用新加坡地域的模型，需要将baseURL替换为：https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1
              baseURL: 'https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1'
          });

          async function getEmbedding() {
              try {
                  const inputTexts = "衣服的质量杠杠的";
                  const completion = await openai.embeddings.create({
                      model: "qwen3.7-text-embedding",
                      input: inputTexts
                  });

                  console.log(JSON.stringify(completion, null, 2));
              } catch (error) {
                  console.error('Error:', error);
              }
          }

          getEmbedding();
          ```

          ```bash
          curl --location 'https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/embeddings' \
          --header "Authorization: Bearer $DASHSCOPE_API_KEY" \
          --header 'Content-Type: application/json' \
          --data '{
              "model": "qwen3.7-text-embedding",
              "input": "衣服的质量杠杠的"
          }'
          ```
        </CodeGroup>
      </Tab>

      <Tab title="DashScope">
        <CodeGroup dropdown>
          ```python
          import os
          import dashscope
          # 以下为华北2（北京）地域的配置，调用时请将{WorkspaceId}替换为真实的业务空间ID，各地域的region取值不同。
          client = dashscope.Client(
              # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
              # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
              api_key=os.getenv("DASHSCOPE_API_KEY"),
              workspace="{WorkspaceId}",
              region="cn-beijing",
          )
          input_text = "衣服的质量杠杠的"
          resp = client.embeddings.create(
              model="qwen3.7-text-embedding",
              input=input_text,
          )

          print(resp)
          ```

          ```java expandable
          import com.alibaba.dashscope.embeddings.TextEmbedding;
          import com.alibaba.dashscope.embeddings.TextEmbeddingParam;
          import com.alibaba.dashscope.embeddings.TextEmbeddingResult;
          import com.alibaba.dashscope.exception.NoApiKeyException;
          import com.alibaba.dashscope.utils.Constants;

          import java.util.Collections;

          public class Main {
              // 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的配置不同。
              static {Constants.baseHttpApiUrl="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1";}
              public static void main(String[] args) {
                  String inputTexts = "衣服的质量杠杠的";
                  try {
                      // 构建请求参数
                      TextEmbeddingParam param = TextEmbeddingParam
                              .builder()
                              .model("qwen3.7-text-embedding")
                              // 输入文本
                              .texts(Collections.singleton(inputTexts))
                              .build();

                      // 创建模型实例并调用
                      TextEmbedding textEmbedding = new TextEmbedding();
                      TextEmbeddingResult result = textEmbedding.call(param);

                      // 输出结果
                      System.out.println(result);

                  } catch (NoApiKeyException e) {
                      // 捕获并处理API Key未设置的异常
                      System.err.println("调用 API 时发生异常: " + e.getMessage());
                      System.err.println("请检查您的 API Key 是否已正确配置。");
                      e.printStackTrace();
                  }
              }
          }
          ```

          ```bash
          # ======= 重要提示 =======
          # 各地域API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
          # 以下为华北2（北京）地域的URL，各地域的URL不同。
          # === 执行时请删除该注释 ===
          curl --location 'https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding' \
          --header "Authorization: Bearer $DASHSCOPE_API_KEY" \
          --header 'Content-Type: application/json' \
          --data '{
              "model": "qwen3.7-text-embedding",
              "input": {
                  "texts": [
                  "衣服的质量杠杠的"
                  ]
              }
          }'
          ```
        </CodeGroup>
      </Tab>
    </Tabs>
  </Tab>

  <Tab title="多模态独立向量">
    可为文本、图片、视频等不同模态的内容分别生成独立的向量，适用于需要单独处理每种内容类型的场景。

    > 多模态独立向量化功能需要通过 DashScope SDK 或 API 来调用，不支持 OpenAI 兼容接口调用或在控制台直接使用。

    <CodeGroup dropdown>
      ```python Python
      import dashscope
      import json
      import os
      # 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
      client = dashscope.Client(
          # 若没有配置环境变量，请用百炼API Key将下行替换为：api_key="sk-xxx",
          # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
          api_key=os.getenv('DASHSCOPE_API_KEY'),
          workspace="{WorkspaceId}",
          region="cn-beijing",
      )

      # 输入可以是视频
      # video = "https://help-static-aliyun-doc.aliyuncs.com/file-manage-files/zh-CN/20250107/lbcemt/new+video.mp4"
      # input = [{'video': video}]
      # 或图片
      image = "https://dashscope.oss-cn-beijing.aliyuncs.com/images/256_1.png"
      input = [{'image': image}]
      resp = client.multimodal.embeddings.create(
          model="tongyi-embedding-vision-plus",
          input=input
      )

      print(json.dumps(resp.model_dump(), indent=4))
      ```

      ```java Java expandable
      import com.alibaba.dashscope.embeddings.MultiModalEmbedding;
      import com.alibaba.dashscope.embeddings.MultiModalEmbeddingItemImage;
      import com.alibaba.dashscope.embeddings.MultiModalEmbeddingItemVideo;
      import com.alibaba.dashscope.embeddings.MultiModalEmbeddingParam;
      import com.alibaba.dashscope.embeddings.MultiModalEmbeddingResult;
      import com.alibaba.dashscope.exception.ApiException;
      import com.alibaba.dashscope.exception.NoApiKeyException;
      import com.alibaba.dashscope.exception.UploadFileException;
      import com.alibaba.dashscope.utils.Constants;

      import java.util.Collections;

      public class Main {
          // 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的配置不同。
          static {Constants.baseHttpApiUrl="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1";}
          public static void main(String[] args) {
              try {
                  MultiModalEmbedding embedding = new MultiModalEmbedding();
                  // 输入可以是视频
                  // MultiModalEmbeddingItemVideo video = new MultiModalEmbeddingItemVideo(
                  //     "https://help-static-aliyun-doc.aliyuncs.com/file-manage-files/zh-CN/20250107/lbcemt/new+video.mp4");
                  // 或图片
                  MultiModalEmbeddingItemImage image = new MultiModalEmbeddingItemImage(
                      "https://dashscope.oss-cn-beijing.aliyuncs.com/images/256_1.png");

                  MultiModalEmbeddingParam param = MultiModalEmbeddingParam.builder()
                      .model("tongyi-embedding-vision-plus")
                      .contents(Collections.singletonList(image))
                      .build();

                  MultiModalEmbeddingResult result = embedding.call(param);
                  System.out.println(result);

              } catch (ApiException | NoApiKeyException | UploadFileException e) {
                  System.err.println("调用 API 时发生异常: " + e.getMessage());
                  e.printStackTrace();
              }
          }
      }
      ```
    </CodeGroup>
  </Tab>

  <Tab title="多模态融合向量">
    可将文本、图片、视频等不同模态的内容融合成一个融合向量，适用于文搜图、图搜图、文搜视频、跨模态检索等场景。

    > 多模态融合向量功能需要通过 Python DashScope SDK 或 API 来调用，暂不支持 OpenAI 兼容接口、Java DashScope SDK 调用或在控制台直接使用。

    - `qwen3-vl-embedding`：同时支持融合向量和独立向量生成。在多模态独立向量的基础上增加 bool 类型字段 `enable_fusion`，当 `enable_fusion=true` 时返回融合向量。
    - `qwen2.5-vl-embedding`：仅支持融合向量，不支持独立向量。
    - `tongyi-embedding-vision-plus-2026-03-06` 和 `tongyi-embedding-vision-flash-2026-03-06`：同时支持融合向量和独立向量。融合向量通过将 text、image、video 放在同一个 content 对象中实现，无需 enable\_fusion 参数。

    <Tabs>
      <Tab title="Python">
        ```python expandable
        import dashscope
        import json
        import os
        # 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
        client = dashscope.Client(
            # 若没有配置环境变量，请用百炼API Key将下行替换为：api_key="sk-xxx",
            # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
            api_key=os.getenv("DASHSCOPE_API_KEY"),
            workspace="{WorkspaceId}",
            region="cn-beijing",
        )

        # 多模态融合向量：将文本、图片、视频融合成一个融合向量
        # 适用于跨模态检索、图搜等场景
        text = "这是一段测试文本，用于生成多模态融合向量"
        image = "https://dashscope.oss-cn-beijing.aliyuncs.com/images/256_1.png"
        video = "https://help-static-aliyun-doc.aliyuncs.com/file-manage-files/zh-CN/20250107/lbcemt/new+video.mp4"

        # 输入包含文本、图片、视频，通过 enable_fusion 参数生成融合向量
        input_data = [
            {"text": text},
            {"image": image},
            {"video": video}
        ]

        # 使用 qwen3-vl-embedding 生成融合向量
        resp = client.multimodal.embeddings.create(
            model="qwen3-vl-embedding",
            input=input_data,
            enable_fusion=True,
            # 可选参数：指定向量维度（支持 2560, 2048, 1536, 1024, 768, 512, 256，默认 2560）
            # dimension = 1024
        )

        print(json.dumps(resp.model_dump(), indent=4))
        ```

        以下示例使用 `tongyi-embedding-vision-plus-2026-03-06` 生成融合向量。与 `qwen3-vl-embedding` 不同，该模型通过将 text、image、video 放在同一个 content 对象中实现融合，无需 `enable_fusion` 参数。

        ```python expandable
        import dashscope
        import json
        import os
        # 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
        client = dashscope.Client(
            # 若没有配置环境变量，请用百炼API Key将下行替换为：api_key="sk-xxx",
            # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
            api_key=os.getenv("DASHSCOPE_API_KEY"),
            workspace="{WorkspaceId}",
            region="cn-beijing",
        )

        # tongyi-embedding-vision-plus-2026-03-06 融合向量示例
        # 将 text、image 放在同一个 content 对象中，无需 enable_fusion 参数
        text = "白色运动鞋，轻量透气，适合跑步和日常穿着"
        image = "https://dashscope.oss-cn-beijing.aliyuncs.com/images/256_1.png"

        # 同一对象中的多模态内容会被融合为 1 个向量（type 为 "fused"）
        input_data = [
            {"text": text, "image": image}
        ]

        resp = client.multimodal.embeddings.create(
            model="tongyi-embedding-vision-plus-2026-03-06",
            input=input_data,
            # 可选参数：指定向量维度（支持 1152, 1024, 512, 256, 128, 64，默认 1152）
            dimension=1152
        )

        print(json.dumps(resp.model_dump(), indent=4))
        ```
      </Tab>

      <Tab title="Java（HTTP）">
        ```java expandable
        import java.net.URI;
        import java.net.http.HttpClient;
        import java.net.http.HttpRequest;
        import java.net.http.HttpResponse;

        public class Main {
            public static void main(String[] args) throws Exception {
                // 若没有配置环境变量，请用百炼API Key将下行替换为：String apiKey = "sk-xxx";
                String apiKey = System.getenv("DASHSCOPE_API_KEY");

                // 多模态融合向量：通过 enable_fusion 将文本、图片、视频融合成一个融合向量
                String requestBody = "{"
                        + "\"model\": \"qwen3-vl-embedding\","
                        + "\"input\": {"
                        + "  \"contents\": ["
                        + "    {\"text\": \"这是一段测试文本，用于生成多模态融合向量\"},"
                        + "    {\"image\": \"https://dashscope.oss-cn-beijing.aliyuncs.com/images/256_1.png\"},"
                        + "    {\"video\": \"https://help-static-aliyun-doc.aliyuncs.com/file-manage-files/zh-CN/20250107/lbcemt/new+video.mp4\"}"
                        + "  ]"
                        + "},"
                        + "\"parameters\": {"
                        + "  \"enable_fusion\": true"
                        + "}"
                        + "}";

                HttpClient client = HttpClient.newHttpClient();
                HttpRequest request = HttpRequest.newBuilder()
                        .uri(URI.create("https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding"))
                        .header("Authorization", "Bearer " + apiKey)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString(requestBody))
                        .build();

                HttpResponse<String> response = client.send(request, HttpResponse.BodyHandlers.ofString());
                System.out.println(response.body());
            }
        }
        ```

        以下示例使用 `tongyi-embedding-vision-plus-2026-03-06` 生成融合向量。与 `qwen3-vl-embedding` 不同，该模型通过将 text、image 放在同一个 content 对象中实现融合，无需 `enable_fusion` 参数。

        ```java expandable
        import java.net.URI;
        import java.net.http.HttpClient;
        import java.net.http.HttpRequest;
        import java.net.http.HttpResponse;

        public class Main {
            public static void main(String[] args) throws Exception {
                // 若没有配置环境变量，请用百炼API Key将下行替换为：String apiKey = "sk-xxx";
                String apiKey = System.getenv("DASHSCOPE_API_KEY");

                // tongyi-embedding-vision-plus-2026-03-06 融合向量
                // 将 text、image 放在同一个 content 对象中，无需 enable_fusion 参数
                String requestBody = "{"
                        + "\"model\": \"tongyi-embedding-vision-plus-2026-03-06\","
                        + "\"input\": {"
                        + "  \"contents\": ["
                        + "    {"
                        + "      \"text\": \"白色运动鞋，轻量透气，适合跑步和日常穿着\","
                        + "      \"image\": \"https://dashscope.oss-cn-beijing.aliyuncs.com/images/256_1.png\""
                        + "    }"
                        + "  ]"
                        + "},"
                        + "\"parameters\": {"
                        + "  \"dimension\": 1152"
                        + "}"
                        + "}";

                HttpClient client = HttpClient.newHttpClient();
                HttpRequest request = HttpRequest.newBuilder()
                        .uri(URI.create("https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding"))
                        .header("Authorization", "Bearer " + apiKey)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString(requestBody))
                        .build();

                HttpResponse<String> response = client.send(request, HttpResponse.BodyHandlers.ofString());
                System.out.println(response.body());
            }
        }
        ```
      </Tab>
    </Tabs>
  </Tab>
</Tabs>

## 模型选择 <span id="a74af50386cer" />

选择合适的模型取决于您的输入数据类型和应用场景。

- <strong>处理纯文本或代码</strong>：推荐使用`qwen3.7-text-embedding` 。它是当前性能最强的模型，支持任务指令（instruct）、稀疏向量等高级功能，能覆盖绝大多数文本处理场景。若更关注成本与吞吐，可使用轻量版 `qwen3.7-text-embedding-flash`，它同样支持任务指令（instruct）与三种向量输出类型，并保持 201 种语言和 128K 上下文，向量维度可在 256\~1024 范围内选择。
- <strong>处理多模态内容</strong>：

  - <strong>融合向量：</strong>若要将单模态或混合模态输入表征为融合向量，适用于跨模态检索、图搜等场景，可使用 `qwen2.5-vl-embedding`、`qwen3-vl-embedding`、`tongyi-embedding-vision-plus-2026-03-06` 或 `tongyi-embedding-vision-flash-2026-03-06`。例如，输入一张衬衫图片并附加文本”找相似风格但更显年轻的款式”，模型能将图像和文本指令融合成一个向量进行理解。
  - <strong>独立向量：</strong>若要为每个输入（如图片和其对应的文字标题）生成独立的向量，可选择 `tongyi-embedding-vision-plus`、`tongyi-embedding-vision-flash`、`tongyi-embedding-vision-plus-2026-03-06`、`tongyi-embedding-vision-flash-2026-03-06` 或通用多模态模型`multimodal-embedding-v1`为每个输入部分（图片、文字）生成一个独立的向量。
- <strong>处理大规模数据</strong>：若您需要处理大规模、非实时的文本数据，建议使用 `qwen3.7-text-embedding`、`qwen3.7-text-embedding-flash` 或 `text-embedding-v4` 并结合 [OpenAI兼容-Batch调用](/zh/model-studio/batch-interfaces-compatible-with-openai)，以显著降低成本。

下表包含所有可用向量化模型的详细规格。

### 文本向量 <span id="ee47f9d186aa2" />

<Tabs>
  <Tab title="北京">
    <table style={{ display: "table", tableLayout: "fixed", width: "100%" }}>
      <colgroup>
        <col style={{ width: "15.477338%" }} />

        <col style={{ width: "18.948891%" }} />

        <col style={{ width: "9.064609%" }} />

        <col style={{ width: "10.945034%" }} />

        <col style={{ width: "9.78785%" }} />

        <col style={{ width: "13.741562%" }} />

        <col style={{ width: "22.034716%" }} />
      </colgroup>

      <thead>
        <tr>
          <th>
            <strong>模型名称</strong>
          </th>

          <th>
            <strong>向量维度</strong>
          </th>

          <th>
            <strong>批次大小</strong>
          </th>

          <th>
            <strong>单批次最大处理Token数（</strong>[注](/zh/model-studio/billing-for-model-studio)<strong>）</strong>
          </th>

          <th>
            <strong>单价（每千输入Token）</strong>
          </th>

          <th>
            <strong>免费额度</strong>[（注）](/zh/model-studio/new-free-quota#977b13081ab56)
          </th>

          <th>
            <strong>支持语种</strong>
          </th>
        </tr>
      </thead>

      <tbody>
        <tr>
          <td>
            qwen3.7-text-embedding
          </td>

          <td>
            2560、2,048、1,536、1,024（默认）、768、512、256
          </td>

          <td>
            20
          </td>

          <td>
            128,000
          </td>

          <td>
            0.0005元

            [Batch接口调用](/zh/model-studio/batch-interfaces-compatible-with-openai)：0.00025元
          </td>

          <td>
            100万Token

            有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）
          </td>

          <td rowSpan={2}>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语等201种主流语种与方言

            <Accordion title="所有支持语言">
              <strong>汉藏语系</strong>：中文（简体中文、繁体中文、粤语）、缅甸语、藏语、梅泰语

              <strong>印欧语系</strong>：英语、法语、葡萄牙语、德语、罗马尼亚语、瑞典语、丹麦语、保加利亚语、俄语、捷克语、希腊语、乌克兰语、西班牙语、荷兰语、斯洛伐克语、克罗地亚语、波兰语、立陶宛语、挪威语（博克马尔语）、挪威尼诺斯克语、波斯语、斯洛文尼亚语、古吉拉特语、拉脱维亚语、意大利语、奥克语、尼泊尔语、马拉地语、白俄罗斯语、塞尔维亚语、卢森堡语、威尼斯语、阿萨姆语、威尔士语、西里西亚语、阿斯图里亚语、恰蒂斯加尔语、阿瓦德语、迈蒂利语、博杰普尔语、信德语、爱尔兰语、法罗语、印地语、旁遮普语、孟加拉语、奥里雅语、塔吉克语、东意第绪语、伦巴第语、利古里亚语、西西里语、弗留利语、撒丁岛语、加利西亚语、加泰罗尼亚语、冰岛语、托斯克语、阿尔巴尼亚语、林堡语、罗马尼亚语、达里语、南非荷兰语、马其顿语僧伽罗语、乌尔都语、马加希语、波斯尼亚语、亚美尼亚语、拉特加利亚语、苏格兰盖尔语、中库尔德语、北库尔德语、南普什图语、梵语、敦达里语、马尔瓦里语、阿希拉尼语、巴盖利语、巴格里语、本德利语、布拉吉语、库马翁语、克什米尔语

              <strong>亚非语系</strong>：阿拉伯语（标准语、内志语、黎凡特语、埃及语、摩洛哥语、美索不达米亚语、塔伊兹-阿德尼语、突尼斯语、海湾语、阿尔及利亚语、苏丹语、利比亚语）、希伯来语、马耳他语、阿姆哈拉语、提格里尼亚语、卡比尔语、索马里语、西中奥罗莫语、豪萨语

              <strong>南岛语系</strong>：印度尼西亚语、马来语、他加禄语、宿务语、爪哇语、巽他语、米南加保语、巴厘岛语、班加语、邦阿西楠语、伊洛科语、瓦雷语（菲律宾）、高原马达加斯加语、马达加斯加语、布吉语、毛利语、萨摩亚语、夏威夷语、斐济语

              德拉威语：泰米尔语、泰卢固语、卡纳达语、马拉雅拉姆语

              突厥语系：土耳其语、北阿塞拜疆语、北乌兹别克语、哈萨克语、巴什基尔语、鞑靼语、克里米亚鞑靼语、吉尔吉斯语、土库曼语、维吾尔语

              <strong>壮侗语系</strong>：泰语、老挝语、掸语

              <strong>乌拉尔语系</strong>：芬兰语、爱沙尼亚语、匈牙利语、草原马里语

              <strong>南亚语系</strong>：越南语、高棉语

              <strong>尼日尔-刚果语系</strong>：约鲁巴语、埃维语、卢旺达语、林加拉语、北索托语、尼扬贾语、绍纳语、南索托语、茨瓦纳语、科萨语、祖鲁语、卢干达语、斯瓦蒂语、聪加语、通布卡语、文达语、乔奎语、卢巴-卡赛语、隆迪语、姆本杜语、基库尤语、刚果语、尼日利亚富拉语、沃洛夫语、丰语、卡比耶语、莫西语、阿坎语、特维语、班巴拉语、伊博语

              <strong>其他</strong>：日语、韩语、格鲁吉亚语、巴斯克语、海地语、帕皮阿门托语、卡布维尔迪亚努语、托克皮辛语、斯瓦希里语、中部艾马拉语、图卢语、那加语、尼日利亚皮钦语、毛里求斯克里奥尔语、桑戈语、阿亚库乔克丘亚语、喀尔喀蒙古语、西南丁卡语、努埃尔语、瓜拉尼语
            </Accordion>
          </td>
        </tr>

        <tr>
          <td>
            qwen3.7-text-embedding-flash
          </td>

          <td>
            1,024（默认）、768、512、256
          </td>

          <td>
            20
          </td>

          <td>
            128,000
          </td>

          <td>
            0.000125元

            [Batch接口调用](/zh/model-studio/batch-interfaces-compatible-with-openai)：0.000063元
          </td>

          <td>
            100万Token

            有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-v4

            > 属于[Qwen3-Embedding](https://qwenlm.github.io/zh/blog/qwen3-embedding/)系列
          </td>

          <td>
            2,048、1,536、1,024（默认）、768、512、256、128、64
          </td>

          <td rowSpan={2}>
            10
          </td>

          <td>
            33,000
          </td>

          <td>
            0.0005元

            [Batch接口调用](/zh/model-studio/batch-interfaces-compatible-with-openai)：0.00025元
          </td>

          <td>
            100万Token

            有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语等100+主流语种
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-v3
          </td>

          <td>
            1,024（默认）、768、512、256、128或64
          </td>

          <td>
            8,192
          </td>

          <td>
            0.0005元

            [Batch接口调用](/zh/model-studio/batch-interfaces-compatible-with-openai)：0.00025元
          </td>

          <td rowSpan={3}>
            无免费额度
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语等50+主流语种
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-v2
          </td>

          <td rowSpan={4}>
            1,536
          </td>

          <td rowSpan={2}>
            25
          </td>

          <td rowSpan={4}>
            2,048
          </td>

          <td rowSpan={2}>
            0.0007元

            [Batch接口调用](/zh/model-studio/batch-interfaces-compatible-with-openai)：0.00035元
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-v1
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-async-v2
          </td>

          <td rowSpan={2}>
            100,000
          </td>

          <td rowSpan={2}>
            0.0007元
          </td>

          <td>
            2000万Token

            有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-async-v1
          </td>

          <td>
            无免费额度
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语
          </td>
        </tr>
      </tbody>
    </table>
  </Tab>

  <Tab title="新加坡">
    <table style={{ display: "table", tableLayout: "fixed", width: "100%" }}>
      <colgroup>
        <col style={{ width: "15.49%" }} />

        <col style={{ width: "18.97%" }} />

        <col style={{ width: "9.04%" }} />

        <col style={{ width: "10.92%" }} />

        <col style={{ width: "9.83%" }} />

        <col style={{ width: "13.8%" }} />

        <col style={{ width: "21.95%" }} />
      </colgroup>

      <thead>
        <tr>
          <th>
            <strong>模型名称</strong>
          </th>

          <th>
            <strong>向量维度</strong>
          </th>

          <th>
            <strong>批次大小</strong>
          </th>

          <th>
            <strong>单批次最大处理Token数（</strong>[注](/zh/model-studio/billing-for-model-studio)<strong>）</strong>
          </th>

          <th>
            <strong>单价（每千输入Token）</strong>
          </th>

          <th>
            <strong>免费额度</strong>[（注）](/zh/model-studio/new-free-quota#977b13081ab56)
          </th>

          <th>
            <strong>支持语种</strong>
          </th>
        </tr>
      </thead>

      <tbody>
        <tr>
          <td>
            qwen3.7-text-embedding
          </td>

          <td>
            2560、2,048、1,536、1,024（默认）、768、512、256
          </td>

          <td>
            20
          </td>

          <td>
            128,000
          </td>

          <td>
            0.000525元
          </td>

          <td rowSpan={3}>
            无免费额度
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语等201种主流语种与方言

            <Accordion title="所有支持语言">
              <strong>汉藏语系</strong>：中文（简体中文、繁体中文、粤语）、缅甸语、藏语、梅泰语

              <strong>印欧语系</strong>：英语、法语、葡萄牙语、德语、罗马尼亚语、瑞典语、丹麦语、保加利亚语、俄语、捷克语、希腊语、乌克兰语、西班牙语、荷兰语、斯洛伐克语、克罗地亚语、波兰语、立陶宛语、挪威语（博克马尔语）、挪威尼诺斯克语、波斯语、斯洛文尼亚语、古吉拉特语、拉脱维亚语、意大利语、奥克语、尼泊尔语、马拉地语、白俄罗斯语、塞尔维亚语、卢森堡语、威尼斯语、阿萨姆语、威尔士语、西里西亚语、阿斯图里亚语、恰蒂斯加尔语、阿瓦德语、迈蒂利语、博杰普尔语、信德语、爱尔兰语、法罗语、印地语、旁遮普语、孟加拉语、奥里雅语、塔吉克语、东意第绪语、伦巴第语、利古里亚语、西西里语、弗留利语、撒丁岛语、加利西亚语、加泰罗尼亚语、冰岛语、托斯克语、阿尔巴尼亚语、林堡语、罗马尼亚语、达里语、南非荷兰语、马其顿语僧伽罗语、乌尔都语、马加希语、波斯尼亚语、亚美尼亚语、拉特加利亚语、苏格兰盖尔语、中库尔德语、北库尔德语、南普什图语、梵语、敦达里语、马尔瓦里语、阿希拉尼语、巴盖利语、巴格里语、本德利语、布拉吉语、库马翁语、克什米尔语

              <strong>亚非语系</strong>：阿拉伯语（标准语、内志语、黎凡特语、埃及语、摩洛哥语、美索不达米亚语、塔伊兹-阿德尼语、突尼斯语、海湾语、阿尔及利亚语、苏丹语、利比亚语）、希伯来语、马耳他语、阿姆哈拉语、提格里尼亚语、卡比尔语、索马里语、西中奥罗莫语、豪萨语

              <strong>南岛语系</strong>：印度尼西亚语、马来语、他加禄语、宿务语、爪哇语、巽他语、米南加保语、巴厘岛语、班加语、邦阿西楠语、伊洛科语、瓦雷语（菲律宾）、高原马达加斯加语、马达加斯加语、布吉语、毛利语、萨摩亚语、夏威夷语、斐济语

              德拉威语：泰米尔语、泰卢固语、卡纳达语、马拉雅拉姆语

              突厥语系：土耳其语、北阿塞拜疆语、北乌兹别克语、哈萨克语、巴什基尔语、鞑靼语、克里米亚鞑靼语、吉尔吉斯语、土库曼语、维吾尔语

              <strong>壮侗语系</strong>：泰语、老挝语、掸语

              <strong>乌拉尔语系</strong>：芬兰语、爱沙尼亚语、匈牙利语、草原马里语

              <strong>南亚语系</strong>：越南语、高棉语

              <strong>尼日尔-刚果语系</strong>：约鲁巴语、埃维语、卢旺达语、林加拉语、北索托语、尼扬贾语、绍纳语、南索托语、茨瓦纳语、科萨语、祖鲁语、卢干达语、斯瓦蒂语、聪加语、通布卡语、文达语、乔奎语、卢巴-卡赛语、隆迪语、姆本杜语、基库尤语、刚果语、尼日利亚富拉语、沃洛夫语、丰语、卡比耶语、莫西语、阿坎语、特维语、班巴拉语、伊博语

              <strong>其他</strong>：日语、韩语、格鲁吉亚语、巴斯克语、海地语、帕皮阿门托语、卡布维尔迪亚努语、托克皮辛语、斯瓦希里语、中部艾马拉语、图卢语、那加语、尼日利亚皮钦语、毛里求斯克里奥尔语、桑戈语、阿亚库乔克丘亚语、喀尔喀蒙古语、西南丁卡语、努埃尔语、瓜拉尼语
            </Accordion>
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-v4

            > 属于[Qwen3-Embedding](https://qwenlm.github.io/zh/blog/qwen3-embedding/)系列
          </td>

          <td>
            2,048、1,536、1,024（默认）、768、512、256、128、64
          </td>

          <td rowSpan={2}>
            10
          </td>

          <td rowSpan={2}>
            8,192
          </td>

          <td rowSpan={2}>
            0.000514元
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语等100+主流语种
          </td>
        </tr>

        <tr>
          <td>
            text-embedding-v3
          </td>

          <td>
            1,024（默认）、768、512、256、128或64
          </td>

          <td>
            中文、英语、西班牙语、法语、葡萄牙语、印尼语、日语、韩语、德语、俄罗斯语等50+主流语种
          </td>
        </tr>
      </tbody>
    </table>
  </Tab>
</Tabs>

<Note>
  批次大小指单次API调用中能处理的文本数量上限。例如，text-embedding-v4的批次大小为10，意味着一次请求最多可传入10个文本进行向量化，且每个文本不得超过 8192 个Token。这个限制适用于：

  - 字符串数组输入：数组最多包含10个元素。
  - 文件输入：文本文件最多包含10行文本。
</Note>

### 多模态向量 <span id="a05d738632511" />

模型根据用户的输入生成连续向量，这些输入可以是文本、图片或视频。适用于视频分类、图像分类、图文检索，以文/图搜图，以文/图搜视频等任务场景。

> 接口支持单段文本、单张图片或单个视频文件的上传，也允许不同类型组合（如文本+图片），部分模型支持同类型内容的多个输入（如多张图片），请参考具体模型的限制说明。

<Tabs>
  <Tab title="北京">
    <table style={{ display: "table", tableLayout: "fixed", width: "100%" }}><colgroup><col style={{ width: "14.3%" }} /><col style={{ width: "14.3%" }} /><col style={{ width: "14.3%" }} /><col style={{ width: "14.3%" }} /><col style={{ width: "14.3%" }} /><col style={{ width: "14.3%" }} /><col style={{ width: "14.2%" }} /></colgroup><thead><tr><th><p><strong>模型名称</strong></p></th><th><p><strong>向量维度</strong></p></th><th><p><strong>文本长度限制</strong></p></th><th><p><strong>图片大小限制</strong></p></th><th><p><strong>视频大小限制</strong></p></th><th><p><strong>单价（每千输入Token）</strong></p></th><th><p><strong>免费额度</strong><a href="/zh/model-studio/new-free-quota#977b13081ab56">（注）</a></p></th></tr></thead><tbody><tr><td><p>qwen3-vl-embedding</p></td><td><p>2560（默认）, 2048, 1536, 1024, 768, 512, 256</p></td><td rowSpan={2}><p>32,000 Token</p></td><td><p>单张大小不超过<strong>10 MB</strong></p></td><td rowSpan={2}><p>视频文件大小不超过 <strong>50 MB</strong></p></td><td rowSpan={2}><p>图片/视频：0.0018元</p><p>文本：0.0007元</p></td><td><p>100万Token</p><p>有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）</p></td></tr><tr><td><p>qwen2.5-vl-embedding</p></td><td><p>2048, 1024（默认）, 768, 512</p></td><td><p>单张大小不超过<strong>5 MB</strong></p></td><td><p>无免费额度</p></td></tr><tr><td><p>tongyi-embedding-vision-plus-2026-03-06</p></td><td><p>1152（默认）, 1024, 512, 256, 128, 64</p></td><td rowSpan={4}><p>1,024 Token</p></td><td rowSpan={2}><p>建议单张大小不超过<strong>5 MB</strong>，最大<strong>10 MB。</strong>支持多图，最多支持输入<strong>64张</strong></p></td><td rowSpan={2}><p>视频文件大小不超过 <strong>50 MB</strong></p><p>且编码类型为H.264/H.265</p></td><td><p>0.0005元</p></td><td><p>无免费额度</p></td></tr><tr><td><p>tongyi-embedding-vision-flash-2026-03-06</p></td><td><p>768（默认）, 512, 256, 128, 64</p></td><td><p>0.00015元</p></td><td><p>无免费额度</p></td></tr><tr><td><p>tongyi-embedding-vision-plus</p></td><td><p>1152（默认）, 1024, 512, 256, 128, 64</p></td><td rowSpan={2}><p>单张大小不超过<strong>3 MB</strong>。支持多图，最多支持输入<strong>8张</strong></p></td><td rowSpan={2}><p>视频文件大小不超过 <strong>10 MB</strong></p></td><td><p>0.0005元</p></td><td><p>100万Token</p><p>有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）</p></td></tr><tr><td><p>tongyi-embedding-vision-flash</p></td><td><p>768（默认）, 512, 256, 128, 64</p></td><td><p>0.00015元</p></td><td><p>100万Token</p><p>有效期：自开通百炼/模型发布/申请通过之日起90天（以较晚者为准）</p></td></tr><tr><td><p>multimodal-embedding-v1</p></td><td><p>1,024</p></td><td><p>512 Token</p></td><td><p>单张大小不超过<strong>3 MB</strong></p></td><td><p>视频文件大小不超过 <strong>10 MB</strong></p></td><td><p>图片/视频：0.0009 元</p><p>文本：0.0007 元</p></td><td><p>无免费额度</p></td></tr></tbody></table>
  </Tab>

  <Tab title="新加坡">
    <table style={{ display: "table", tableLayout: "fixed", width: "100%" }}><colgroup><col style={{ width: "23.796549%" }} /><col style={{ width: "11.080836%" }} /><col style={{ width: "11.625795%" }} /><col style={{ width: "18.80109%" }} /><col style={{ width: "18.80109%" }} /><col style={{ width: "15.894641%" }} /></colgroup><thead><tr><th><p><strong>模型名称</strong></p></th><th><p><strong>向量维度</strong></p></th><th><p><strong>文本长度限制</strong></p></th><th><p><strong>图片大小限制</strong></p></th><th><p><strong>视频大小限制</strong></p></th><th><p><strong>单价（每千输入Token）</strong></p></th></tr></thead><tbody><tr><td><p>tongyi-embedding-vision-plus</p></td><td><p>1152（默认）, 1024, 512, 256, 128, 64</p></td><td><p>1,024 Token</p></td><td rowSpan={2}><p>最多 <strong>8 张</strong>且单张大小不超过<strong>3 MB</strong></p></td><td rowSpan={2}><p>视频文件大小不超过 <strong>10 MB</strong></p></td><td><p>0.0005元</p></td></tr><tr><td><p>tongyi-embedding-vision-flash</p></td><td><p>768（默认）, 512, 256, 128, 64</p></td><td><p>1,024 Token</p></td><td><p>0.00015元</p></td></tr></tbody></table>
  </Tab>
</Tabs>

#### 输入与语种限制 <span id="993adb781aelw" />

<table style={{ display: "table", tableLayout: "fixed", width: "100%" }}>
  <colgroup>
    <col style={{ width: "20.04%" }} />

    <col style={{ width: "20.04%" }} />

    <col style={{ width: "20.04%" }} />

    <col style={{ width: "19.94%" }} />

    <col style={{ width: "19.94%" }} />
  </colgroup>

  <thead>
    <tr>
      <th colSpan={5}>
        <strong>多模态融合向量模型</strong>
      </th>
    </tr>

    <tr>
      <th>
        <strong>模型</strong>
      </th>

      <th>
        <strong>文本</strong>
      </th>

      <th>
        <strong>图片</strong>
      </th>

      <th>
        <strong>视频</strong>
      </th>

      <th>
        <strong>单次请求条数</strong>
      </th>
    </tr>
  </thead>

  <tbody>
    <tr>
      <td>
        qwen3-vl-embedding
      </td>

      <td>
        支持中、英、日、韩、法、德等33种主流语言

        <Accordion title="所有支持语言">
          中文、日语、韩语、印尼语、越南语、泰语、英语、法语、德语、俄语、葡萄牙语、西班牙语、意大利语、瑞典语、丹麦语、捷克语、挪威语、荷兰语、芬兰语、土耳其语、波兰语、斯瓦希里语、罗马尼亚语、塞尔维亚语、希腊语、哈萨克语、乌兹别克语、宿务语、阿拉伯语、乌尔都语、波斯语、印地语 / 天城语、希伯来语。
        </Accordion>
      </td>

      <td rowSpan={2}>
        JPEG, PNG, WEBP, BMP, TIFF, ICO, DIB, ICNS, SGI（支持URL或Base64）
      </td>

      <td rowSpan={2}>
        MP4, AVI, MOV（仅支持URL）
      </td>

      <td>
        一次请求中传入内容元素总数不超过 20。图片数量不超过10，视频数量不超过1。
      </td>
    </tr>

    <tr>
      <td>
        qwen2.5-vl-embedding
      </td>

      <td>
        支持中、英、日、韩、法、德等11种主流语言

        <Accordion title="所有支持语言">
          中文、英语、日语、韩语、法语、德语、俄语、葡萄牙语、西班牙语、意大利语、印尼语
        </Accordion>
      </td>

      <td>
        一次请求内，图片、文本、视频、融合对象每种类型最多出现 1 次。
      </td>
    </tr>

    <tr>
      <td colSpan={5}>
        <strong>多模态向量模型</strong>
      </td>
    </tr>

    <tr>
      <td>
        <strong>模型</strong>
      </td>

      <td>
        <strong>文本</strong>
      </td>

      <td>
        <strong>图片</strong>
      </td>

      <td>
        <strong>视频</strong>
      </td>

      <td>
        <strong>单次请求条数</strong>
      </td>
    </tr>

    <tr>
      <td>
        tongyi-embedding-vision-plus-2026-03-06
      </td>

      <td rowSpan={2}>
        支持中、英、日、韩等超30种主流语言

        <Accordion title="所有支持语言">
          中文、日语、韩语、印尼语、越南语、泰语、英语、法语、德语、俄语、葡萄牙语、西班牙语、意大利语、瑞典语、丹麦语、捷克语、挪威语、荷兰语、芬兰语、土耳其语、波兰语、斯瓦希里语、罗马尼亚语、塞尔维亚语、希腊语、哈萨克语、乌兹别克语、宿务语、阿拉伯语、乌尔都语、波斯语、印地语 / 天城语、希伯来语。
        </Accordion>
      </td>

      <td rowSpan={2}>
        JPEG, PNG, WEBP, BMP, TIFF, ICO, DIB, ICNS, SGI（支持URL或Base64）
      </td>

      <td rowSpan={2}>
        MP4, MPEG, MOV, MPG, WEBM, AVI, FLV, MKV（仅支持URL）
      </td>

      <td rowSpan={2}>
        一次请求中传入内容元素总数不超过 20，单次图片总数不超过64，视频数量不超过8。
      </td>
    </tr>

    <tr>
      <td>
        tongyi-embedding-vision-flash-2026-03-06
      </td>
    </tr>

    <tr>
      <td>
        tongyi-embedding-vision-plus
      </td>

      <td rowSpan={2}>
        中文与英文
      </td>

      <td rowSpan={2}>
        JPG, PNG, BMP (支持URL或Base64)
      </td>

      <td rowSpan={3}>
        MP4, MPEG, MOV, MPG, WEBM, AVI, FLV, MKV（仅支持URL）
      </td>

      <td rowSpan={2}>
        暂无传入内容元素数量限制，输入内容Token数不超过单批次处理Token数量上限即可。
      </td>
    </tr>

    <tr>
      <td>
        tongyi-embedding-vision-flash
      </td>
    </tr>

    <tr>
      <td>
        multimodal-embedding-v1
      </td>

      <td>
        中文与英文
      </td>

      <td>
        JPG, PNG, BMP (支持URL或Base64)
      </td>

      <td>
        一次请求中传入内容元素总数不超过 20；图片、视频各最多 1 条，文本最多 20 条，共享总条数上限。
      </td>
    </tr>
  </tbody>
</table>

## 核心功能 <span id="50a0f41076ngn" />

### 切换向量维度 <span id="c2f07398beub8" />

`qwen3.7-text-embedding`、`qwen3.7-text-embedding-flash`、`text-embedding-v4` 、 `text-embedding-v3`、`tongyi-embedding-vision-plus`、`tongyi-embedding-vision-flash`、`tongyi-embedding-vision-plus-2026-03-06`、`tongyi-embedding-vision-flash-2026-03-06`、`qwen3-vl-embedding`和`qwen2.5-vl-embedding`支持自定义向量维度。更高的维度能保留更丰富的语义信息，但也会相应增加存储和计算成本。

- <strong>通用场景（推荐）</strong>：1024 维度是性能与成本的最佳平衡点，适用于绝大多数语义检索任务。
- <strong>追求精度</strong>：对于高精度要求领域，可选择 1536 或 2048 维度。这会带来一定的精度提升，但存储和计算开销会显著增加。
- <strong>资源受限</strong>：在对成本极其敏感的场景下，可选择 768 及以下维度。这能显著降低资源消耗，但会损失部分语义信息。

<CodeGroup>
  ```python OpenAI兼容接口
  import os
  from openai import OpenAI

  client = OpenAI(
      # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
      api_key=os.getenv("DASHSCOPE_API_KEY"),
      # 以下是北京地域base-url，如果使用新加坡地域的模型，需要将base_url替换为：https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1
      base_url="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
  )

  resp = client.embeddings.create(
      model="qwen3.7-text-embedding",
      input=["喜欢，以后还来这里买"],
      # 将向量维度设置为 256
      dimensions=256
  )
  print(f"向量维度: {len(resp.data[0].embedding)}")
  ```

  ```python DashScope
  import os
  import dashscope
  # 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
  client = dashscope.Client(
      # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
      # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
      api_key=os.getenv("DASHSCOPE_API_KEY"),
      workspace="{WorkspaceId}",
      region="cn-beijing",
  )
  resp = client.embeddings.create(
      model="qwen3.7-text-embedding",
      input=["喜欢，以后还来这里买"],
      # 将向量维度设置为 256
      dimension=256
  )

  print(f"向量维度: {len(resp.embeddings[0].embedding)}")
  ```
</CodeGroup>

### 区分查询与文档文本 (text\_type) <span id="92608abc9dcxe" />

> 该参数目前仅支持通过DashScope SDK及API启用。

为了在搜索类任务中取得最佳效果，应根据任务目标对不同的内容进行有针对性的向量化处理，以充分发挥各自的作用。`text_type` 参数正是为此设计：

- `text_type: 'query'`：用于用户输入的<strong>查询文本</strong>。模型将生成一个类似“标题”的向量，更具方向性，专为“提问”和“查找”进行优化。
- `text_type: 'document'` (默认值)：用于存入底库的<strong>文档文本</strong>。模型将生成一个类似“正文”的向量，包含更全面的信息，专为“被匹配”进行优化。

当使用短文本去匹配长文本时，应区分 `query` 和 `document`。而在聚类、分类等所有文本处于相同角色的任务中，则无需设置此参数。

### 使用任务指令提升效果 (instruct) <span id="eb35b65eben45" />

> 该参数目前仅支持通过DashScope SDK及API启用。

通过提供明确的英文任务指令（instruct），可以引导 `qwen3.7-text-embedding`、`qwen3.7-text-embedding-flash` 和 `text-embedding-v4` 模型针对特定检索场景优化向量质量，有效提升精度。其中 `qwen3.7-text-embedding` 在指令遵循能力上对比 text-embedding-v4 提升了 <strong>16.4%</strong>，建议优先使用。使用此功能时，必须将 `text_type` 参数设置为 `query`。

```python
# 场景：为搜索引擎构建文档向量时，可以添加指令以优化用于检索的向量质量。
resp = client.embeddings.create(
    model="qwen3.7-text-embedding",
    input="机器学习的相关论文",
    text_type="query",
    instruct="Given a research paper query, retrieve relevant research paper"
)
```

### 稠密与稀疏向量 <span id="58a9ececa45lw" />

> 该参数目前仅支持通过DashScope SDK及API启用。

`qwen3.7-text-embedding`、`qwen3.7-text-embedding-flash`、`text-embedding-v4`和`text-embedding-v3`支持输出三种类型的向量，以适应不同检索策略的需求。其中 `qwen3.7-text-embedding` 的 Sparse Embedding 采用全新类 SPLADE 训练策略，效果提升 <strong>8.4%</strong>，并新增跨语言检索支持。

<table style={{ display: "table", tableLayout: "fixed", width: "100%" }}><colgroup><col style={{ width: "25%" }} /><col style={{ width: "25%" }} /><col style={{ width: "25%" }} /><col style={{ width: "25%" }} /></colgroup><thead><tr><th><p><strong>向量类型 (output\_type)</strong></p></th><th><p><strong>核心优势</strong></p></th><th><p><strong>主要不足</strong></p></th><th><p><strong>典型应用场景</strong></p></th></tr></thead><tbody><tr><td><p>dense</p></td><td><p><strong>深度语义理解</strong>，能识别同义词和上下文，与召回结果更相关。</p></td><td><p><strong>计算和存储成本较高</strong>；无法保证关键词的精确匹配。</p></td><td><p>语义搜索、智能问答、内容推荐。</p></td></tr><tr><td><p>sparse</p></td><td><p><strong>高计算效率</strong>，专注于关键词的<strong>精确匹配</strong>和快速过滤。</p></td><td><p><strong>牺牲了语义理解能力</strong>，无法处理同义词或上下文。</p></td><td><p>日志检索、商品SKU搜索、精确信息过滤。</p></td></tr><tr><td><p>dense\&sparse</p></td><td><p>结合语义与关键词，搜索效果最好。<strong>生成成本不变</strong>，API调用开销与单向量模式相同。</p></td><td><p><strong>存储需求大</strong>，系统架构和检索逻辑更复杂。</p></td><td><p>高质量、生产级的混合搜索引擎。</p></td></tr></tbody></table>

## 应用示例 <span id="a356aa16bdi40" />

> 以下为功能演示代码。在生产环境中，请预先计算向量并持久化存储在向量数据库中，检索时仅需计算查询向量。

### 语义搜索 <span id="5141fd5463kr0" />

通过计算查询与文档之间的向量相似度，实现精准的语义匹配。

```python expandable
import os
import dashscope
import numpy as np
# 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
client = dashscope.Client(
    # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
    # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    workspace="{WorkspaceId}",
    region="cn-beijing",
)

def cosine_similarity(a, b):
    """计算余弦相似度"""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))

def semantic_search(query, documents, top_k=5):
    """语义搜索"""
    # 生成查询向量
    query_resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=query,
        dimension=1024
    )
    query_embedding = query_resp.embeddings[0].embedding

    # 生成文档向量
    doc_resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=documents,
        dimension=1024
    )

    # 计算相似度
    similarities = []
    for i, doc_emb in enumerate(doc_resp.embeddings):
        similarity = cosine_similarity(query_embedding, doc_emb.embedding)
        similarities.append((i, similarity))

    # 排序并返回top_k结果
    similarities.sort(key=lambda x: x[1], reverse=True)
    return [(documents[i], sim) for i, sim in similarities[:top_k]]

# 使用示例
documents = [
    "人工智能是计算机科学的一个分支",
    "机器学习是实现人工智能的重要方法",
    "深度学习是机器学习的一个子领域"
]
query = "什么是AI？"
results = semantic_search(query, documents, top_k=2)
for doc, sim in results:
    print(f"相似度: {sim:.3f}, 文档: {doc}")

```

### 推荐系统 <span id="e42c4bf795jh8" />

通过分析用户历史行为向量，发现用户的兴趣偏好并推荐相似物品。

```python expandable
import os
import dashscope
import numpy as np
# 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
client = dashscope.Client(
    # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
    # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    workspace="{WorkspaceId}",
    region="cn-beijing",
)

def cosine_similarity(a, b):
    """计算余弦相似度"""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))
def build_recommendation_system(user_history, all_items, top_k=10):
    """构建推荐系统"""
    # 生成用户历史向量
    history_resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=user_history,
        dimension=1024
    )

    # 计算用户偏好向量（取平均）
    user_embedding = np.mean([
        emb.embedding for emb in history_resp.embeddings
    ], axis=0)

    # 生成所有物品向量
    items_resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=all_items,
        dimension=1024
    )

    # 计算推荐分数
    recommendations = []
    for i, item_emb in enumerate(items_resp.embeddings):
        score = cosine_similarity(user_embedding, item_emb.embedding)
        recommendations.append((all_items[i], score))

    # 排序并返回推荐结果
    recommendations.sort(key=lambda x: x[1], reverse=True)
    return recommendations[:top_k]

# 使用示例
user_history = ["科幻类", "动作类", "悬疑类"]
all_movies = ["未来世界", "太空探险", "古代战争", "浪漫之旅", "超级英雄"]
recommendations = build_recommendation_system(user_history, all_movies)
for movie, score in recommendations:
    print(f"推荐分数: {score:.3f}, 电影: {movie}")
```

### 文本聚类 <span id="d5c766dd40q98" />

通过分析向量间的距离，将相似的文本自动分组。

```python expandable
# 需要安装 scikit-learn: pip install scikit-learn
import os
import dashscope
import numpy as np
from sklearn.cluster import KMeans
# 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
client = dashscope.Client(
    # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
    # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    workspace="{WorkspaceId}",
    region="cn-beijing",
)

def cluster_texts(texts, n_clusters=2):
    """将一组文本进行聚类"""
    # 1. 获取所有文本的向量
    resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=texts,
        dimension=1024
    )
    embeddings = np.array([item.embedding for item in resp.embeddings])

    # 2. 使用KMeans算法进行聚类
    kmeans = KMeans(n_clusters=n_clusters, random_state=0, n_init='auto').fit(embeddings)

    # 3. 整理并返回结果
    clusters = {i: [] for i in range(n_clusters)}
    for i, label in enumerate(kmeans.labels_):
        clusters[label].append(texts[i])
    return clusters

# 使用示例
documents_to_cluster = [
    "手机公司A发售新款手机",
    "搜索引擎公司B推出新款系统",
    "世界杯决赛阿根廷对阵法国",
    "奥运会中国队再添一金",
    "某公司发布最新AI芯片",
    "欧洲杯赛事报道"
]
clusters = cluster_texts(documents_to_cluster, n_clusters=2)
for cluster_id, docs in clusters.items():
    print(f"--- 类别 {cluster_id} ---")
    for doc in docs:
        print(f"- {doc}")
```

### 文本分类 <span id="122d8699273b2" />

通过计算输入文本与预定义标签的向量相似度，实现在没有预先标记的示例的情况下，对新类别进行识别和分类。

```python expandable
import os
import dashscope
import numpy as np
# 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
client = dashscope.Client(
    # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
    # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    workspace="{WorkspaceId}",
    region="cn-beijing",
)

def cosine_similarity(a, b):
    """计算余弦相似度"""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))

def classify_text_zero_shot(text, labels):
    """零样本文本分类"""
    # 1. 获取输入文本和所有标签的向量
    resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=[text] + labels,
        dimension=1024
    )
    embeddings = resp.embeddings
    text_embedding = embeddings[0].embedding
    label_embeddings = [emb.embedding for emb in embeddings[1:]]

    # 2. 计算与每个标签的相似度
    scores = [cosine_similarity(text_embedding, label_emb) for label_emb in label_embeddings]

    # 3. 返回相似度最高的标签
    best_match_index = np.argmax(scores)
    return labels[best_match_index], scores[best_match_index]

# 使用示例
text_to_classify = "这件衣服的料子很舒服，款式也好看"
possible_labels = ["数码产品", "服装配饰", "食品饮料", "家居生活"]

label, score = classify_text_zero_shot(text_to_classify, possible_labels)
print(f"输入文本: '{text_to_classify}'")
print(f"最匹配的分类是: '{label}' (相似度: {score:.3f})")
```

### 异常检测 <span id="b12ec1e5ebdp5" />

通过计算文本向量与正常样本中心的向量相似度，识别出与常规模式显著不同的异常数据。

> 示例代码中的阈值（threshold）仅为演示目的。在真实业务场景中，相似度的具体数值会因数据内容和分布的不同而变化，没有一个固定的阈值。建议基于自己的数据集来校准此值。

```python expandable
import os
import dashscope
import numpy as np
# 以下为华北2（北京）地域的配置，调用时请将WorkspaceId替换为真实的业务空间ID，各地域的region取值不同。
client = dashscope.Client(
    # 若没有配置环境变量，请用阿里云百炼API Key将下行替换为：api_key="sk-xxx",
    # 各地域的API Key不同。获取API Key：https://help.aliyun.com/zh/model-studio/get-api-key
    api_key=os.getenv("DASHSCOPE_API_KEY"),
    workspace="{WorkspaceId}",
    region="cn-beijing",
)

def cosine_similarity(a, b):
    """计算余弦相似度"""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))

def detect_anomaly(new_comment, normal_comments, threshold=0.6):
    # 1. 向量化所有正常评论和新评论
    all_texts = normal_comments + [new_comment]
    resp = client.embeddings.create(
        model="qwen3.7-text-embedding",
        input=all_texts,
        dimension=1024
    )
    embeddings = [item.embedding for item in resp.embeddings]

    # 2. 计算正常评论的中心向量（平均值）
    normal_embeddings = np.array(embeddings[:-1])
    normal_center_vector = np.mean(normal_embeddings, axis=0)

    # 3. 计算新评论与中心向量的相似度
    new_comment_embedding = np.array(embeddings[-1])
    similarity = cosine_similarity(new_comment_embedding, normal_center_vector)

    # 4. 判断是否为异常
    is_anomaly = similarity < threshold
    return is_anomaly, similarity

# 使用示例
normal_user_comments = [
    "今天的会议很有成效",
    "项目进展顺利",
    "下周发布新版本",
    "用户反馈良好"
]

test_comments = {
    "正常评论": "功能符合预期",
    "异常-无意义乱码": "asdfghjkl zxcvbnm"
}

print("--- 异常检测示例 ---")
for desc, comment in test_comments.items():
    is_anomaly, score = detect_anomaly(comment, normal_user_comments)
    result = "是" if is_anomaly else "否"
    print(f"评论: '{comment}'")
    print(f"是否为异常: {result} (与正常样本相似度: {score:.3f})\n")
```

## API参考 <span id="13089dd842upm" />

- <strong>通用文本向量</strong>

  - [同步处理模型接口API详情](/zh/model-studio/text-embedding-synchronous-api)
  - [批处理模型接口API详情](/zh/model-studio/text-embedding-batch-api)
- <strong>多模态向量</strong>

  [多模态向量模型接口API详情](/zh/model-studio/multimodal-embedding-api-reference)

## 错误码 <span id="efc117f59a2gm" />

如果模型调用失败并返回报错信息，请参见[错误码](/zh/model-studio/error-code)进行解决。

## 限流 <span id="73848402f9nin" />

关于模型的限流条件，请参见[限流](/zh/model-studio/rate-limit)。

## 模型性能(MTEB/CMTEB) <span id="2bab6468f7h2h" />

### 评测基准

- <strong>MTEB</strong>：大规模文本嵌入评测基准，综合评估分类、聚类、检索等任务的通用性。
- <strong>CMTEB</strong>：中文大规模文本嵌入评测基准，专门针对中文文本的评测。
- 分数范围0-100，数值越高代表效果越优。

<table style={{ display: "table", tableLayout: "fixed", width: "100%" }}><colgroup><col style={{ width: "21.787709%" }} /><col style={{ width: "12.011173%" }} /><col style={{ width: "25.558659%" }} /><col style={{ width: "13.268156%" }} /><col style={{ width: "27.374302%" }} /></colgroup><thead><tr><th><p><strong>模型</strong></p></th><th><p><strong>MTEB</strong></p></th><th><p><strong>MTEB（Retrieval task）</strong></p></th><th><p><strong>CMTEB</strong></p></th><th><p><strong>CMTEB (Retrieval task)</strong></p></th></tr></thead><tbody><tr><td><p>text-embedding-v1</p></td><td><p>58.30</p></td><td><p>45.47</p></td><td><p>59.84</p></td><td><p>56.59</p></td></tr><tr><td><p>text-embedding-v2</p></td><td><p>60.13</p></td><td><p>49.49</p></td><td><p>62.17</p></td><td><p>62.78</p></td></tr><tr><td><p>text-embedding-v3（64维度）</p></td><td><p>57.40</p></td><td><p>46.52</p></td><td><p>59.19</p></td><td><p>62.03</p></td></tr><tr><td><p>text-embedding-v3（128维度）</p></td><td><p>60.19</p></td><td><p>52.51</p></td><td><p>63.81</p></td><td><p>68.22</p></td></tr><tr><td><p>text-embedding-v3（256维度）</p></td><td><p>61.13</p></td><td><p>54.41</p></td><td><p>65.92</p></td><td><p>71.07</p></td></tr><tr><td><p>text-embedding-v3（512维度）</p></td><td><p>62.11</p></td><td><p>54.30</p></td><td><p>66.81</p></td><td><p>71.88</p></td></tr><tr><td><p>text-embedding-v3（768维度）</p></td><td><p>62.43</p></td><td><p>54.74</p></td><td><p>67.90</p></td><td><p>72.29</p></td></tr><tr><td><p>text-embedding-v3（1024维度）</p></td><td><p>63.39</p></td><td><p>55.41</p></td><td><p>68.92</p></td><td><p>73.23</p></td></tr><tr><td><p>text-embedding-v4（512维度）</p></td><td><p>64.73</p></td><td><p>56.34</p></td><td><p>68.79</p></td><td><p>73.33</p></td></tr><tr><td><p>text-embedding-v4（1024维度）</p></td><td><p>68.36</p></td><td><p>59.30</p></td><td><p>70.14</p></td><td><p>73.98</p></td></tr><tr><td><p>text-embedding-v4（2048维度）</p></td><td><p>71.58</p></td><td><p>61.97</p></td><td><p>71.99</p></td><td><p>75.01</p></td></tr></tbody></table>
