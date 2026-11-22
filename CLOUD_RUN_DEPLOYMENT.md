# SheetMedic 课程演示的 Cloud Run 部署

Cloud Run 用一个 HTTPS 地址提供 Flask 页面和实时修复。观众打开链接后可以加载示例或上传 `.xlsx`，执行修复，查看前后公式与试算结果，并下载工作簿。Google 账号用于配置项目，观众无需登录。

## 1. 创建项目并关联结算账户

1. 打开 [Google Cloud 项目管理](https://console.cloud.google.com/cloud-resource-manager)，点 **创建项目**。项目名称可以写 `SheetMedic Demo`。
2. 记下实际生成的 **Project ID**。如果创建项目时未关联结算账户，在 [Cloud Billing](https://console.cloud.google.com/billing) 中把该项目关联到结算账户。
3. 在控制台顶部切到新项目，点右上角 **Activate Cloud Shell**。Cloud Shell 已安装 `gcloud`，可以直接运行下面的 bash 命令。 [创建项目](https://docs.cloud.google.com/resource-manager/docs/creating-managing-projects) · [打开 Cloud Shell](https://docs.cloud.google.com/shell/docs/run-gcloud-commands)

## 2. 上传部署包并启用服务

在 Cloud Shell 的菜单中选择 **Upload**，上传交付的 `sheetmedic-cloud-run.zip` 到默认目录。下面使用当前项目 ID `sheetmedic`，区域为俄勒冈州的 `us-west1`。使用其他项目时，请改第一行的 Project ID。 [上传文件](https://docs.cloud.google.com/shell/docs/uploading-and-downloading-files) · [Cloud Run 区域](https://docs.cloud.google.com/run/docs/locations)

```bash
PROJECT_ID='sheetmedic'
REGION='us-west1'
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')" &&
gcloud config set project "$PROJECT_ID" &&
unzip -o "$HOME/sheetmedic-cloud-run.zip" -d "$HOME/sheetmedic-cloud-run" &&
cd "$HOME/sheetmedic-cloud-run" &&
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com compute.googleapis.com \
  --project="$PROJECT_ID" &&
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role=roles/run.builder
```

Cloud Build 从部署包里的 Dockerfile 构建镜像，镜像由 Artifact Registry 保存。新授予的构建权限可能需要几分钟生效。 [从源代码部署 Cloud Run](https://docs.cloud.google.com/run/docs/deploying-source-code)

## 3. 设置运行身份与密钥

以下命令在首次部署时执行一次。输入提示出现后，从现有 txt 文件复制项目专用 API key 并粘贴到 Cloud Shell。输入不会回显，绑定的运行身份只可读取这两个 Secret。

```bash
RUNTIME_SA="sheetmedic-runtime@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud iam service-accounts create sheetmedic-runtime \
  --project="$PROJECT_ID" --display-name="SheetMedic Cloud Run" &&
(
  read -r -s -p "SheetMedic API key: " SHEETMEDIC_KEY </dev/tty || exit 1
  printf '\n'
  if [[ -z "${SHEETMEDIC_KEY//[[:space:]]/}" ]]; then
    printf 'API key 为空。\n' >&2
    exit 1
  fi
  printf '%s' "$SHEETMEDIC_KEY" | gcloud secrets create sheetmedic-openai-key \
    --project="$PROJECT_ID" --replication-policy=automatic --data-file=-
) &&

openssl rand -hex 32 | gcloud secrets create sheetmedic-session-signing \
  --project="$PROJECT_ID" --replication-policy=automatic --data-file=- &&

for secret in sheetmedic-openai-key sheetmedic-session-signing; do
  gcloud secrets add-iam-policy-binding "$secret" \
    --member="serviceAccount:$RUNTIME_SA" \
    --project="$PROJECT_ID" --role=roles/secretmanager.secretAccessor || break
done
```

部署前可运行 `gcloud secrets versions list sheetmedic-openai-key --project="$PROJECT_ID"` 确认存在状态为 `ENABLED` 的版本。API key 和 Cookie 签名密钥在服务启动时由 Secret Manager 提供。 [Cloud Run 密钥](https://docs.cloud.google.com/run/docs/configuring/services/secrets)

## 4. 发布并验证

```bash
KEY_RESOURCE="$(gcloud secrets versions list sheetmedic-openai-key --project="$PROJECT_ID" \
  --filter='state=ENABLED' --sort-by='~createTime' --limit=1 --format='value(name)')" &&
[[ -n "$KEY_RESOURCE" ]] &&
gcloud run deploy sheetmedic --project="$PROJECT_ID" --source=. --region="$REGION" \
  --service-account="$RUNTIME_SA" --no-invoker-iam-check \
  --min=0 --max=1 --cpu=1 --memory=1Gi --concurrency=2 --timeout=180 \
  --set-env-vars=SHEETMEDIC_MODEL=gpt-6.1-sol \
  --set-secrets="SHEETMEDIC_API_KEY=sheetmedic-openai-key:${KEY_RESOURCE##*/},SHEETMEDIC_SESSION_SECRET=sheetmedic-session-signing:1" &&

SERVICE_URL="$(gcloud run services describe sheetmedic --region="$REGION" \
  --project="$PROJECT_ID" --format='value(status.url)')" &&
curl --fail --silent --show-error "$SERVICE_URL/health" &&
printf '\n%s\n' "$SERVICE_URL"
```

用无痕窗口打开输出的服务地址。点 **Payroll summary**，再点 **Run SheetMedic**。预期结果为 **50,000**，结果区会显示原公式、修复公式和重算值。点 **Download workbook** 保存工作簿。 [Cloud Run 公开访问](https://docs.cloud.google.com/run/docs/authenticating/public)

演示服务在每个实例上按小时限制实时修复次数，镜像默认 30 次。工作簿暂存在实例内，实例重启后需要重新加载。演示时用下载功能保存结果。
