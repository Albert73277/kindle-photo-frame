# Kindle iCloud 共享相簿静态电子相框实现计划

**Goal:** 构建一个无数据库、零服务器的静态生成工具，定时从 iCloud 共享相簿拉取照片，优化为 Kindle Paperwhite 3（1072×1448）16 级灰阶抖动图像，并生成兼容 Kindle 5.16.2.1.1 体验版浏览器的静态网页，通过 GitHub Actions 自动部署到 GitHub Pages。

**Architecture:** 由 `sync_album.py` 通过 Apple 公开 `sharedstreams` API（处理 HTTP 330 `X-Apple-MMe-Host` 节点重定向）拉取照片、使用 `Pillow` 做 EXIF 方向矫正与 16 级灰阶 Floyd-Steinberg 抖动裁切，将静态图片与基于 ES5 语法的 `index.html` 输出到可配置随机子目录 `dist/<SITE_PATH_SECRET>/`。GitHub Actions 每 30 分钟运行一次构建并发布到 GitHub Pages。

**Tech Stack:** Python 3.13, Pillow, requests (or stdlib urllib), HTML5 + ES5 JavaScript, GitHub Actions (`actions/deploy-pages`).

## Global Constraints
- 无数据库，无常驻后端服务器；不修改或越狱 Kindle 系统。
- 目标分辨率默认竖屏 `1072 × 1448`，支持配置横屏 `1448 × 1072`，支持 `cover`（居中裁切）与 `contain`（完整加白边）模式。
- 前端仅使用兼容老式 WebKit 的 ES5 语法（`var`、`XMLHttpRequest`、`setInterval`），不依赖现代 ES6+ API。
- 若配置 `SITE_PATH_SECRET`，相册输出在 `dist/<SECRET>/`，根路径生成空白页与 `robots.txt`（`Disallow: /`）。

## Review Focus
1. Apple 共享相簿接口返回 HTTP 330（`X-Apple-MMe-Host` 在 Header 或 JSON body 中）时必须正确切换主机并重试。
2. iCloud 链接输入格式多样（完整 URL `https://www.icloud.com/sharedalbum/#B0z...` 或裸 Token `B0z...`），解析函数需兼容。
3. 带 EXIF 旋转标记的手机竖拍照片需先 `exif_transpose` 再计算宽高裁切，否则会横倒。
4. 空相簿或部分图片下载失败时，单张失败应跳过并记录警告，不使整次构建崩溃（或给出明确错误页）。
5. 路径秘钥前后带斜杠或为空时，输出目录拼接不得越界或破坏 `dist/` 结构。

---

## Tasks
1. **Task 1 (`icloud_client.py`)**: 共享相簿 Token 解析、HTTP 330 重定向处理、`webstream` 与 `webasseturls` 拉取、单张高质量图片挑选。
2. **Task 2 (`image_processor.py`)**: EXIF 自动摆正、`cover`/`contain` 缩放裁切、16 级灰阶调色板与 Floyd-Steinberg 抖动输出。
3. **Task 3 (`templates/index.html` & `sync_album.py`)**: ES5 兼容静态轮播模板、静态站点生成器（支持 `SITE_PATH_SECRET`、`robots.txt`、增量/输出清理）与 CLI 入口。
4. **Task 4 (`tests/test_sync.py`)**: 覆盖 Token 解析、330 重定向、图像处理尺寸与色彩模式、路径隔离与 ES5 模板渲染的单元测试。
5. **Task 5 (`.github/workflows/sync-pages.yml` & `README.md`)**: GitHub Actions 自动同步部署工作流与完整配置指南。
