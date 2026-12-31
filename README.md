# Kindle 电子相框（零服务器静态托管版 · 支持 iPhone 快捷指令）

将闲置的 **Kindle Paperwhite 3（1448 × 1072，300 ppi）** 免越狱改造为自动更新的桌面电子相框。无需数据库、无需租用云主机，借助 **GitHub Actions + GitHub Pages** 免费转码并发布为纯静态网页。

## 特性
- **手机端一键传图**：通过 iPhone 自带「快捷指令」从系统相册分享菜单直接上传照片到仓库，上传即自动触发构建更新（完全绕开国区 iCloud 共享相簿「公共网站」卡顿限制；同时也兼容 iCloud 共享相簿公开链接）。
- **零服务器 & 零数据库**：纯静态网页 + ES5 脚本，已适配 Kindle `5.16.2.1.1` 自带「体验版浏览器」。
- **墨水屏专用画质优化**：自动读取 EXIF 摆正方向，按 PW3 分辨率裁切（默认竖屏 `1072 × 1448`），经 **16 级灰阶 + Floyd-Steinberg 抖动** 处理，画质细腻自然。
- **隐私路径隐藏**：支持配置随机子路径秘钥 `SITE_PATH_SECRET` 及 `robots.txt` 禁止搜索引擎收录。

---

## 第一步：本地试跑看效果（可选）

把几张想测试的照片放进本目录的 `source_photos/` 文件夹，然后运行：

```powershell
python -m pip install -r requirements.txt
python sync_album.py --secret-path "my-frame-2026"
```

运行成功后，用浏览器打开生成的 `dist\my-frame-2026\index.html` 即可预览灰阶抖动与轮播效果。

---

## 第二步：部署到 GitHub Pages

1. 在 GitHub 创建一个新仓库，将本目录代码推送到 `main` 分支（注意：**不要**把包含私人照片的 `dist/` 推上去，`.gitignore` 已自动忽略 `dist/`）。
2. 打开仓库 **Settings -> Pages**，将 **Source** 改为 **GitHub Actions**。
3. 打开仓库 **Settings -> Secrets and variables -> Actions**：
   - 在 **Secrets** 中添加（均可选）：
     - `ICLOUD_ALBUM_URL`（可选）：如果你有可用的外区 iCloud 共享相簿公开链接也可以填入，支持与 `source_photos/` 混合使用；纯用手机快捷指令上传时留空即可。
   - 如需调整路径或版式，可在 **Variables** 中可选添加：
     - `SITE_PATH`：留空则直接发布在根路径 `https://<你的用户名>.github.io/<仓库名>/`；如需隐藏入口，可填随机字符（例如 `k9x7m2p4q8w1`，4~128 位字母/数字/`-`/`_`），变量值可在网页后台直接查看核对。
     - `ORIENTATION`：`portrait`（默认竖屏 `1072×1448`）或 `landscape`（横屏 `1448×1072`）
     - `FIT_MODE`：`cover`（默认铺满居中裁切）或 `contain`（完整显示、两侧留白）
     - `MAX_PHOTOS`：最多保留展示多少张照片（默认 `30`，按文件名倒序取最新照片）
     - `SLIDE_INTERVAL_SEC`：Kindle 端每张切换间隔秒数（默认 `300`，即 5 分钟）
     - `RELOAD_INTERVAL_SEC`：整页刷新拉取新构建的间隔秒数（默认 `3600`，即 1 小时）
     - `IMAGE_FORMAT`：输出图片格式，`jpeg`（默认，体积更小）或 `png`（原无损方案，观感不满意时可切回）
     - `JPEG_QUALITY`：JPEG 质量（默认 `85`，仅 `IMAGE_FORMAT=jpeg` 时生效）

---

## 第三步：配置 iPhone「快捷指令」一键传图（最关键）

### 3.1 生成最小权限 GitHub Token
1. 登录 GitHub -> 右上角头像 -> **Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens** -> **Generate new token**。
2. **Repository access** 选择 **Only select repositories**，只勾选你的这个 Kindle 相框仓库。
3. 展开 **Permissions -> Repository permissions**，把 **Contents** 设为 **Read and write**（其余保持 No access），生成并复制该 Token。

### 3.2 在 iPhone 上新建快捷指令
打开 iPhone「快捷指令」App，点右上角 `+` 新建，按以下顺序添加动作：

1. 点击底部信息栏 `i`（或顶部名称下拉菜单），打开 **「在共享表单中显示」**，将顶部接收类型设为仅勾选 **「图像」**。
2. 添加动作 **「重复每一项」**（对象选 `快捷指令输入`）。
3. 在循环内部依次添加：
   - **「调整图像大小」**（可选，推荐）：宽度填 `1600`，高度留空自动等比缩放，手机上传更快。
   - **「转换图像」**：将上一步的图像转换为 **JPEG**。
   - **「Base64 编码」**：输入为转换后的图像；点开该动作的折叠选项，**务必把「换行符」设为 `无`（None）**（否则 GitHub API 会因换行符报错）。
   - **「格式化日期」**：日期选 `当前日期`，日期格式选 `自定义`，格式字符串填 `yyyyMMdd_HHmmss`。
   - **「获取 URL 内容」**：
     - **URL**：`https://api.github.com/repos/<你的GitHub用户名>/<仓库名>/contents/source_photos/<格式化后的日期>_<重复索引>.jpg`
     - **方法**：`PUT`
     - **标头（Headers）**：
       - `Authorization` -> `Bearer <你复制的GitHub Token>`
       - `Accept` -> `application/vnd.github+json`
       - `User-Agent` -> `KindleFrameShortcut`
     - **请求体（Request Body）**：类型选 `JSON`，添加两个**文本**字段：
       - `message` -> `Add photo from iPhone`
       - `content` -> 选择前面生成的 `Base64 编码` 变量
4. **「结束重复」**。
5. （可选）添加 **「显示通知」**：内容写 `已上传到 Kindle 相框，约 1 分钟后生效`。

### 3.3 日常传图方式
在 iPhone「照片」App 中选中 1 张或多张想展示的照片 -> 点左下角 **分享** -> 往下滑点击你刚建好的快捷指令，即可自动上传到仓库 `source_photos/` 目录，GitHub Actions 会在 1 分钟内自动完成灰阶转换并更新相框网页。

> 如果日后想删掉某些旧照片，直接在 GitHub 网页版仓库进入 `source_photos/` 删除对应图片文件即可。

---

## 第四步：在 Kindle 上打开

1. 确保 Kindle 连上 **2.4GHz Wi-Fi**，并已关闭自动休眠（当前设备根目录已存在 `TESTD_PREVENT_SCREENSAVER`；若重启后恢复休眠，可在 Kindle 首页搜索框输入 `~ds` 回车再次禁用屏保）。
2. 打开「体验版浏览器」，输入你的相框地址：
   - 若未设置 `SITE_PATH`（默认）：`https://<你的用户名>.github.io/<仓库名>/`
   - 若设置了 `SITE_PATH`：`https://<你的用户名>.github.io/<仓库名>/<SITE_PATH>/`
3. 将该网址添加到浏览器**书签**，插上电源线即可长期当作桌面相框使用；轻触画面可手动切换到下一张。
