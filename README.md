# 个人 Wayback 镜像（GitHub Actions）

用 GitHub Actions 的服务器去抓取 `web.archive.org` 上已有的网页快照，并发布到 **GitHub Pages**。
这样，即使你的网络无法直接打开 `web.archive.org`，只要能打开 `github.io`，就能查看抓下来的归档副本。

> 只能抓取 Wayback Machine **已经存档过**的页面，不会新建存档；抓的是“页面 + 显示所需的静态资源”，不会递归抓整站。

## 一、一次性准备

1. 在 GitHub 上新建一个 **Public** 仓库（例如 `wayback-mirror`）。
   - 免费账户的 Private 仓库通常不能使用 GitHub Pages；建议用 Public。
2. 把本文件夹里的所有内容上传到仓库根目录，保持目录结构：
   ```
   .github/workflows/wayback.yml
   scripts/fetch_wayback.py
   docs/
   README.md
   ```
   用网页上传的做法：新建仓库时**不要**勾选 README、.gitignore、License（保持空仓库），
   然后在仓库首页点 **Add file → Upload files**，打开本文件夹，把**里面的全部内容**
   （`.github`、`scripts`、`docs`、`README.md`、`.gitignore`）一起拖进去，
   直接提交到默认分支（一般是 `main`）。GitHub 网页支持拖入文件夹并保留目录结构。
   注意不要连 `wayback-mirror` 这个外层文件夹一起拖，否则路径会变成 `wayback-mirror/.github/...`；
   上传后请确认仓库根目录下能看到 `.github/workflows/wayback.yml` 和 `scripts/fetch_wayback.py`。
3. 打开仓库 **Settings → Pages**：
   - **Build and deployment → Source** 选 **Deploy from a branch**；
   - **Branch** 选你的默认分支（一般是 `main`），目录选 **`/docs`**，点 **Save**。
4. 打开仓库 **Settings → Actions → General**，确认 **Workflow permissions** 允许
   **Read and write permissions**（或至少允许本仓库的 workflow 写入内容），否则最后一步 `git push` 会失败。
5. 如果 **Actions** 页面提示需要启用 workflow，点启用。

## 二、抓取一个页面

1. 打开仓库的 **Actions** 标签页，左侧选 **Fetch Wayback snapshot**，点 **Run workflow**。
2. 填写：
   - **url**（必填）：要抓取的原始网页 URL，例如 `https://example.com/`；
   - **timestamp**（可留空）：希望的时间点，如 `20240101` 或 `20240101120000`；留空 = 最近一次快照；
   - **slug**（可留空）：输出目录名。留空会自动生成；重复使用同一个 slug 会覆盖旧快照。
3. 点 **Run workflow** 等待运行完成。页面资源较多时可能需要几分钟。
   - 第一次建议先用 `https://example.com/`、`timestamp` 留空跑一遍，确认整条链路正常。
4. 运行结束后打开：
   ```
   https://<你的用户名>.github.io/<仓库名>/
   ```
   首页会列出所有快照，点“原始网页”即可打开。GitHub Pages 的部署通常还要等 1～3 分钟。

运行成功的页面会在 **Summary** 里直接给出快照地址。

## 三、限制与注意事项

- 只抓取单个页面 + HTML 中直接引用的图片/CSS/JS 等静态资源；页面里指向其他页面的链接通常仍指向 `web.archive.org`，
  需要单独再抓一次。可以把新的 URL 再运行一遍 workflow。
- CSS 中通过 `url()` 引用的背景图/字体、由 JavaScript 动态加载的内容可能抓不到；需要调用在线接口的动态功能也可能不可用。
- 只能使用 Wayback 已有的快照；找不到时 workflow 会失败并在日志里提示。
- 指定 `timestamp` 时取最接近的快照；实际使用的时间点会显示在首页。
- 快照保存在 `docs/snapshots/<slug>/`，首页 `docs/index.html` 会自动更新。
- 仓库/单文件大小受 GitHub 限制（一般建议仓库不超过 1 GB、单文件不超过 100 MB）；超大页面可能失败。
- 免费账户下 GitHub Pages 需要 Public 仓库，**抓取的页面会公开可见**；不要抓取含隐私或敏感信息的页面。
- 如果 `github.io` 在你的网络里也打不开，这套方案无效，需要换一个你能访问的静态托管。

## 四、常见问题

**找不到快照**
确认 URL 写法完整（带 `https://`），并确认该页面确实被 Wayback 存档过（可在其他网络打开
`web.archive.org` 核对，或换一个时间点再试）。`timestamp` 留空表示取最近一次。

**最后一步 push 失败（403 / permission denied）**
到 **Settings → Actions → General → Workflow permissions** 打开 **Read and write permissions**。
也可能是默认分支有保护规则，阻止了 `github-actions[bot]` 推送。

**首页 404**
检查 **Settings → Pages** 是否设为 `main` 分支的 `/docs` 目录；首次发布需要等待 1～3 分钟。
另外确认 `docs/.nojekyll` 存在（本仓库已包含）。

**页面显示不完整**
部分图片/CSS 可能在 Wayback 里本来就缺失，或者页面本身依赖在线接口。可以换一个时间点重试。

## 五、本地运行（可选）

需要 Python 3 和 `wget`（Linux / macOS / WSL 通常自带；Windows 需自行安装 wget）。

```bash
TARGET_URL="https://example.com/" TIMESTAMP="" SLUG="" python3 scripts/fetch_wayback.py
```

只重建首页（不联网）：

```bash
python3 scripts/fetch_wayback.py --rebuild-index
```
