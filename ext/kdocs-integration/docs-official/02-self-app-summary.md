# 自建应用概述 - WPS开放平台

来源: https://365.kdocs.cn/3rd/open/documents/app-integration-dev/guide/self-app/summary



# [](#自建应用概述)自建应用概述

## [](#什么是企业自建应用)什么是企业自建应用

企业自建应用为仅在单一企业内使用的应用，同时，应用的开发者、管理员和使用者也都归属同一个企业，对外部不可见。企业自建应用仅由企业自行管理，WPS官方和其他第三方不会介入到自建应用的管理和开发流程中。
企业自建应用适用于企业将自研或外采的系统通过标准方式接入WPS 365，为企业员工提供各类IT服务的场景。

## [](#应用开发上架)应用开发上架

企业自建应用的开发流程如下图所示

### [](#1-创建企业自建应用)1. 创建企业自建应用

企业自建应用面向企业内所有成员均可创建使用，但正式在企业内上架需要经过管理员审批。开发者可根据自身需求创建应用并对接WPS 365的开放能力，满足办公场景中的个性化需求。详细步骤请参考：[创建企业自建应用](/3rd/open/documents/app-integration-dev/guide/self-app/create-app)。

### [](#2-配置应用基础信息)2. 配置应用基础信息

详细步骤请参考：[配置应用信息](/3rd/open/documents/app-integration-dev/guide/self-app/fill-introduce)。

### [](#3-配置应用能力信息)3. 配置应用能力信息

详细步骤请参考：[配置应用能力信息](/3rd/open/documents/app-integration-dev/guide/self-app/develop-app)。

### [](#4-开发应用)4. 开发应用

开发者通过[WPS365开放平台能力](/3rd/open/documents/app-integration-dev/wps365/server/api-description/flow)中心，了解想要使用的开放能力与调用方式，线下编写应用代码

### [](#5-申请应用上架)5. 申请应用上架

企业自建应用最终要发布到WPS协作工作台，或要获取企业的接口数据授权，需要经过上架审核。租户管理员审核通过后，应用即可正常使用。
详细步骤请参考：[申请应用上架](/3rd/open/documents/app-integration-dev/guide/self-app/release-app)。

### [](#6-企业审核应用)6. 企业审核应用

企业管理员可在 [企业管理后台-应用市场-应用审核](https://work.wps.cn/xz/app/audit) 处进行审核，也可通过WPS协作【开放平台】机器人推送的审批消息进行审核。 详细步骤请参考：[企业审核应用](/3rd/open/documents/app-integration-dev/guide/self-app/approve-app)。

## [](#应用管理)应用管理

企业管理员可在 [企业管理后台-应用市场-应用管理](https://work.wps.cn/xz/app/manage) 处管理已上架的企业自建应用，包括：启用/禁用应用、修改通讯录权限范围、撤销授权等。

