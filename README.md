# A 股手机选股助手（硬公告进攻池 + 可转债低价底仓）

无需服务器、无需付费 API，依托 **GitHub Pages + GitHub Actions** 实现：
1. **手机网页版看板（PWA）**：支持添加到 iPhone / 安卓主屏幕，像原生 App 一样点开查看最新大额回购、业绩翻倍预增、券商首次覆盖、可转债低价 Top 20，以及个人持仓到期倒计时本。
2. **每周日晚上 20:00 自动推送到手机**：支持微信（PushPlus / Server酱）、企业微信、飞书、钉钉、邮箱，周末准时收到下周精选清单。

---

## 3 分钟免费上线到手机（保姆级步骤）

### 第 1 步：把 `mobile_app` 文件夹上传到 GitHub
1. 登录 GitHub，新建一个仓库（例如叫 `my-stock-radar`，设为 **Public** 才能免费用 GitHub Pages，里面不含任何个人隐私或资金数据）。
2. 把本目录（`d:\股票\mobile_app\`）里的全部文件上传到该仓库根目录（含 `.github/workflows/weekly_update.yml`、`scripts/`、`docs/`、`requirements.txt`）。

### 第 2 步：开启手机网页看板（GitHub Pages）
1. 进入你的 GitHub 仓库 → 点击上方 **Settings** → 左侧 **Pages**。
2. 在 **Build and deployment** 下：
   - Source 选 `Deploy from a branch`
   - Branch 选 `main`，文件夹选 **`/docs`**，点击 **Save**。
3. 等约 1 分钟，页面上方会出现你的专属手机网址：`https://<你的用户名>.github.io/<仓库名>/`。
4. 用手机浏览器打开这个网址：
   - **iPhone Safari**：点底部“分享”图标 → **添加到主屏幕**；
   - **安卓浏览器**：点右上角菜单 → **添加到桌面 / 安装应用**。

### 第 3 步：配置微信/飞书每周自动推送（可选但强烈推荐）
以最方便的免费微信推送 **PushPlus** 为例（其他渠道同理）：
1. 微信搜索并关注 **PushPlus 推送加** 公众号，免费获取你的 `token`。
2. 回到 GitHub 仓库 → **Settings** → **Secrets and variables** → **Actions** → 点击 **New repository secret**：
   - Name 填 `PUSHPLUS_TOKEN`，Value 填你的 token；
   - （可选）再加一个 `DASHBOARD_URL`，Value 填第 2 步生成的手机网页网址，推送里就会附带一键直达链接。
   - *如果你想用企业微信/飞书/钉钉/Server酱/邮箱，对应填 `WECOM_WEBHOOK`、`FEISHU_WEBHOOK`、`DINGTALK_WEBHOOK`、`SERVERCHAN_KEY` 或 `SMTP_HOST/USER/PASS/TO` 即可。*
3. 点仓库上方 **Actions** → 左侧选 **A股选股看板更新与每周手机推送** → 点右侧 **Run workflow** 立即试跑一次，1 分钟后手机就会收到第一条推送！

---

## 本地提前预览方法（电脑/局域网手机也能直接看）
```powershell
cd d:\股票\mobile_app
python scripts/scanner.py
python -m http.server 8080 --directory docs
```
然后在电脑浏览器打开 `http://localhost:8080`（按 F12 切手机视图预览），或在同一 Wi-Fi 下用手机访问 `http://<你电脑的局域网IP>:8080`。
