# HD2CFS-Database

Helldivers2 stratagems database for the [Helldivers2CallForStratagemsOnPhone](https://github.com/WisteFinch/Helldivers2CallForStratagemsOnPhone) project

## Links

The images used in the project are from [Helldivers-2-Stratagems-icons-svg](https://github.com/nvigneux/Helldivers-2-Stratagems-icons-svg)

## 手动更新指南（本 fork 维护用）

本仓库是 HD2CFS（Helldivers2CallForStratagemsOnPhone）的**纯数据仓库**，不包含游戏本体或按键注入程序。App 通过手机/模拟器按这里的“名字 + 图标 + 方向键序列”显示战备，玩家点选后由 App 把方向键输入发给电脑端去按。往这里加一条数据只是让 App 多显示一个可选按钮；游戏里是否真的有这个战备、能不能召唤，取决于游戏版本本身。

### 目录里都是什么

| 路径 | 作用 |
| --- | --- |
| `database/stratagem_db.json` | **核心数据源**。App 在线更新时直接下载并解析它，增删改战备主要改这里。 |
| `database/icons/*.svg` | 每个战备的图标，文件名与 JSON 里的 `icon` 字段对应（不带 `.svg`）。 |
| `stratagem_db.db` | App 首次安装/打包时用的内置 SQLite 副本，和 JSON 内容保持一致即可。 |
| `.github/workflows/static.yml` | 推送到 `main` 后自动生成 `index.json` 并发布 Pages。 |

`database/stratagem_db.json` 中每条战备是 `objects[0].rows` 里的一个 6 元素数组：

```json
[4152, "Shield Piercer", "破盾器", "shield_piercer", "[2,1,3,4,2,1]", 2107]
```

| 位置 | 字段 | 说明 |
| --- | --- | --- |
| 0 | `id` | 正整数主键，不能重复。不写时脚本默认取当前最大 id + 1。 |
| 1 | `name` | 英文名（游戏内显示的英文名，或自定名）。 |
| 2 | `nameZh` | 中文名。 |
| 3 | `icon` | 图标文件名（不含目录、不含 `.svg`），对应 `database/icons/<icon>.svg`。 |
| 4 | `steps` | 召唤按键，**是字符串形式的 JSON 数组**。方向映射：`1=↑ 2=↓ 3=← 4=→`。例如增援 `[1,2,4,3,1]` 即 `↑↓→←↑`。 |
| 5 | `idx` | App 列表里的排序号（升序，越小越靠前），不是主键，但同一分类内习惯连续编号。 |

当前 `idx` 编号段（上游 2026-12-23 数据）：

| idx 范围 | 分类 |
| --- | --- |
| `1..18` | 任务内通用（增援、补给、飞鹰重新武装等） |
| `1001..1012` | 轨道火力 |
| `1101..1108` | 飞鹰 |
| `2001..2004` | 特殊/其他战备 |
| `2101..2132` | 支援武器 |
| `2201..2209` | 背包 |
| `2301..2305` | 护卫犬 |
| `2401..2408` | 载具/机甲 |
| `3001..3014` | 哨戒炮/固定炮台/防御工事 |
| `3101..3104` | 地雷 |

### 方式一：用维护脚本（推荐）

脚本是 `tools/stratagem.py`，只需要 Python 3 标准库，无第三方依赖。它做三件事：校验数据、按游戏箭头录入、自动从 JSON 重建 `stratagem_db.db`。

1. 准备图标：把新战备的 SVG 放进 `database/icons/`，文件名小写下划线风格，例如 `database/icons/new_stratagem.svg`。暂时没有图时可以先用 `--copy-icon-from 现有图标名` 复制一个占位。
2. 在游戏里抄下新战备的召唤按键（按顺序的四个方向）。
3. 运行（在仓库根目录执行）：

```powershell
py -3 tools/stratagem.py add `
  --en "New Stratagem" `
  --zh "新战备" `
  --icon new_stratagem `
  --steps "↑↓→←↑" `
  --idx 2133 `
  --copy-icon-from shield_piercer
```

- `--steps` 支持箭头（`↑↓←→`，也支持 emoji `⬆️⬇️⬅️➡️`）、`U D L R`、`1,2,3,4` 或 JSON 数组 `[1,2,4,3,1]`。
- `--idx` 是显示位置。**不写**则自动追加到最后（最大 idx + 1），最省心；想排在支援武器末尾写 `2133`，想插到某个位置写那个位置的 idx。
- 如果 `--idx` 已被占用：脚本会像上游提交那样，只把**所在连续编号段**里从该位置开始的旧记录 `idx` 全部 +1，为新战备腾出位置，不会动其他分类。例如在 `2101..2132` 插入 `2107`，旧 `2107..2132` 会变成 `2108..2133`。
- `--id` 不写即自动取最大 id + 1；重复的 id 会直接报错并保持文件不变。
- 新图标不存在且没给 `--copy-icon-from` 时会报错，不会写入半截数据。

修改已有战备（例如上游把某战备改了名或按键改了）：

```powershell
py -3 tools/stratagem.py update --id 4152 --steps "↓↑←→↓↑"
py -3 tools/stratagem.py update --id 4152 --zh "新中文名" --en "New English Name" --icon new_icon --copy-icon-from shield_piercer
```

校验与重建：

```powershell
py -3 tools/stratagem.py check        # 校验 id 唯一、steps 合法、图标齐全、SQLite 与 JSON 同步
py -3 tools/stratagem.py rebuild-db   # 手动改完 JSON 后，用它重新生成 stratagem_db.db
py -3 tools/stratagem.py --help
```

`add` / `update` 成功后已自动更新 `database/stratagem_db.json` 和根目录 `stratagem_db.db`（保留上游 JSON 的 4 空格缩进 + CRLF 格式，diff 干净）。

### 方式二：纯手工编辑 JSON

1. 在 `database/icons/` 放入 `<icon>.svg`。
2. 用文本编辑器打开 `database/stratagem_db.json`，在 `objects[0].rows` 数组末尾追加一行（注意 `steps` 是带引号的字符串）：

```json
[4201, "New Stratagem", "新战备", "new_stratagem", "[1,2,4,3,1]", 2133]
```

3. 若是插队而不是追加末尾，按上面的 `idx` 规则把同分类后续记录的 `idx` 各 +1，并保证 `id` 不重复。
4. 运行 `py -3 tools/stratagem.py check`（可能提示 SQLite 未同步），再运行 `py -3 tools/stratagem.py rebuild-db`，最后 `check` 应输出 `OK`。

### 同步上游与自己发布

```powershell
git fetch upstream
git switch main
git merge --ff-only upstream/main    # fork 还没有本地提交时用，能快进
# 如果已有本地提交：git pull --rebase upstream main  然后解决冲突再 git push
```

只 fork 或只 push 到自己的仓库**不会**改变 App 原来读取的官方地址，需要让自己的 fork 托管数据并在 App 里切换：

1. 打开 fork 的 **Settings → Pages → Build and deployment → Source**，选 **GitHub Actions**。如果 Actions 页显示 fork 的工作流被禁用，点启用。
2. 上游工作流最后一步 `Publish to Cloudflare Pages` 用的是 WisteFinch 的 Cloudflare 密钥，fork 里没有这两个 Secret，会报红。自己只用 GitHub Pages 的话，把 `.github/workflows/static.yml` 末尾 `Publish to Cloudflare Pages` 这一步（`uses: cloudflare/wrangler-action@v3` 那一整段）删掉即可。
3. `git push origin main`。推送里只要包含 `database/**` 或 `.github/**` 改动，工作流就会自动生成根目录 `index.json` 并发布。等 Actions 变绿后，浏览器打开验证：

   `https://qmhhcl.github.io/HD2CFS-Database/index.json`

   应能看到类似 `{"date":"...","db_path":"database/stratagem_db.json","icons_path":"database/icons/",...}`，且 `date` 是本次部署时间。
4. App 的数据库更新/数据库渠道里选择**自定义**，填入完整的 `index.json` 地址（例如上面的 URL），确认更新。App 会删除本地旧列表，重新下载 JSON 和全部图标。以后每次想更新：同步上游 → 用脚本补新战备 → push → App 里点一次数据库更新。

> 说明：每次 App 更新数据库都会清空并重建本地战备表，用户在 App 里自建的分组/收藏是否保留取决于 App 自身实现；更新前自己留意备份。
