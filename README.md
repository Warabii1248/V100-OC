# V100-OC

English | [日本語](#日本語)

Overclocking tools for the NVIDIA Tesla V100 PCIe 32GB and the Tesla PG500-216 (both GV100) on Linux:
a VBIOS override held in RAM (VF curve offset and raised XBAR/SYS clock caps), a live HBM2 memory clock change,
HBM2 timing changes, and a temperature / Xid / ECC guard that falls back to stock clocks.

> [!WARNING]
> These tools write GPU registers directly and load a modified VBIOS into the driver. They can hang the GPU,
> corrupt data in VRAM, and cause double-bit ECC errors. A double-bit error makes the card retire the VRAM page
> **permanently** in its InfoROM. Use them only on hardware you are prepared to damage. There is no warranty
> (see [LICENSE](LICENSE)).

## Status: a reference implementation, not a package

This is the exact tool set that runs one machine. It was tested only there, and it will not run elsewhere without
editing (see [What to change for your machine](#what-to-change-for-your-machine)). Read it as a worked example.

| | Tested with |
|---|---|
| Cards | Tesla V100-PCIE-32GB (VBIOS 88.00.7E.00.03), Tesla PG500-216 (VBIOS 88.00.9C.00.01) |
| OS | Ubuntu 26.04.1 LTS, kernel 7.0.0-44-generic |
| Driver | NVIDIA 580.196.07 (proprietary kernel module; the RM `vbios` registry override is used) |
| Toolchain | CUDA 12.4 (nvcc 12.4.131), Python 3.14, Rust 1.100 |

The form it applies on every boot (called **o150**):

| | Stock | o150 |
|---|---|---|
| VBIOS | as flashed | override in RAM: VF curve +150 MHz, XBAR/SYS/NVD caps raised (`*_o150_sec.bin`) |
| Max SM clock | 1380 MHz | 1590 MHz |
| HBM2 clock | 877.5 MHz (V100) / 1107 MHz (PG500) | NDIV 97 = 1309.5 MHz on both cards |
| HBM2 timings (V100) | VBIOS | the "k6" state: 13 timing registers (FBPA CONFIG rows and mode registers) written in steps k4 → k5 → k6 |
| ECC | on | on |

Nothing is written to the card's flash. The VBIOS override and the HBM settings live in RAM, so a reboot gives
stock clocks unless the boot chain applies them again.

## How it works

`gpuoc-boot.service` runs [gpuoc/sr/gpuocboot.sh](gpuoc/sr/gpuocboot.sh) on every boot while `/etc/gpuoc/always` exists:

1. [vbo.sh](gpuoc/sr/vbo.sh) `swap`: writes the V100 image to the driver's `vbios` registry key
   (`/proc/driver/nvidia/registry`) and re-initialises the card with it.
2. [fastboot.sh](gpuoc/sr/fastboot.sh):
   - "S-R" ([sr.sh](gpuoc/sr/sr.sh), [srbar.py](gpuoc/sr/srbar.py)): unbind the V100 from nvidia, secondary bus reset, write one
     scratch register (`0x0015B4`) over BAR0 so that the VBIOS devinit sets a higher HBM PLL coefficient, then bind again
     (the driver's first open runs the POST);
   - the k6 HBM timings ([k6pb/m5a.sh](gpuoc/k6pb/m5a.sh)) and V100 HBM NDIV 97 (`v100-unlock`);
   - [stage3.py](gpuoc/stage3.py) `verify-at sd 97` reads the timing registers and the HBM clock back and compares them with the expected state.
3. [vbo.sh](gpuoc/sr/vbo.sh) `pgswap`: the same override for the PG500.
4. PG500 HBM NDIV 97.
5. [hbmcheck](gpuoc/hbmcheck.cu) of both cards (3 whole-card pattern passes, in parallel; stopped on heat).
6. Serving: the LLM server units are started and `gpuoc-guard.service` ([tempguard.py](gpuoc/sr/tempguard.py)) watches
   temperatures, Xid lines and ECC counters. A trip throttles or stops the cards and writes `/var/lib/gpuoc/hold`.

Failure handling: each attempt is recorded under `/var/lib/gpuoc`. A failed or interrupted attempt makes the next boot
serve at stock clocks; two failures in a row, a pattern error or a guard trip write `hold`, and every boot then stays
at stock clocks until `hold` is moved away. `gpuoc-check.timer` runs [gpuoccheck.sh](gpuoc/sr/gpuoccheck.sh) once a day
while the servers are idle to repeat the pattern test.

[hbm-oc/](hbm-oc/hbm-oc) is an older, standalone service: it only raises the HBM clock with `v100-unlock` and puts a
card back to its boot clock on the first increase of its ECC counters.

## Layout

| Path | Installed as | What |
|---|---|---|
| [v100-unlock/](v100-unlock/Cargo.toml) | `/usr/local/sbin/v100-unlock` | HBM2 PLL (NDIV) change over BAR0, with read-back. MIT, from FBR RAM Downloader, with local changes |
| [gpuoc/](gpuoc/sr/gpuocboot.sh) | `/opt/gpuoc` (`$H` in the scripts) | the boot chain, the guard, the pattern tests |
| [gpuoc/vbios/build_xbar_payload.py](gpuoc/vbios/build_xbar_payload.py) | run offline | builds the override images from **your own** VBIOS dump (comments in Japanese) |
| [systemd/](systemd/gpuoc-boot.service) | `/etc/systemd/system/` | `gpuoc-boot`, `gpuoc-guard`, `gpuoc-check` units and drop-ins |
| [hbm-oc/](hbm-oc/hbm-oc) | `/usr/local/sbin/hbm-oc`, `/etc/hbm-oc.conf`, `/etc/hbm-known-fail.conf` | standalone HBM overclock with an ECC guard |
| [examples/etc/gpuoc/](examples/etc/gpuoc/images) | `/etc/gpuoc/` | which images to load, and the expected ECC mode |

Build:

```sh
(cd v100-unlock && cargo build --release)          # -> target/release/v100-unlock
nvcc -O2 -o gpuoc/hbmcheck gpuoc/hbmcheck.cu
nvcc -O2 -o gpuoc/cuprobe gpuoc/cuprobe.c -lcuda
```

## Not included

- **VBIOS images and dumps.** They are NVIDIA's copyrighted firmware. Dump your own card (`prom-<bus>.bin`, 1 MiB),
  build the images with `build_xbar_payload.py <dump> <out> 1597 <VF offset MHz> sec`, put them in `$H/vbios/`, and replace
  the sha256 list at the top of `vbo.sh` with your own; `vbo.sh` refuses any image not in that list.
- `hbmcheck-diag` and the LLM reference answers (`llm-n82a.jsonl`) used only by the test subcommands `vbo.sh pghbm` and
  `vbo.sh llm` / `pgllm`.
- The power and fan manager the chain calls (`v100-ctl`, `v100-phase`, `v100-tune`), its HBM "park" pieces
  (`hbm-raise`, called by the guard on a trip, and `/run/v100-park.hold`), and the LLM servers themselves.

## What to change for your machine

| What | Where | Value here |
|---|---|---|
| PCI addresses | `gpuocboot.sh`, `gpuoccheck.sh`, `vbo.sh`, `fastboot.sh`, `stage2*.py/sh`, `hbm-oc.conf` | V100 `0000:23:00.0`, PG500 `0000:2d:00.0`, display GPU `0000:25:00.0` |
| GPU UUIDs | `v100-postboot.sh` | placeholders (`nvidia-smi -L`) |
| Install dir and user | all scripts and units | `/opt/gpuoc`, user `gpuoc` (runs the CUDA tests unprivileged) |
| LLM server units started after the chain | `gpuocboot.sh` (`U4`), `tempguard*`, `stage2-ecc.sh` | `llama-server`, `llama-server-fn`, `llama-server-tp`, `llama-server-pg` |
| Maintenance flag read by the request router | `gpuocboot.sh`, `gpuoccheck.sh`, `stage2-ecc.sh` | `/var/lib/gpu-maint` |
| Other programs the chain stops or checks for | `fastboot.sh`, `vbo.sh`, `sr.sh` | `hostdeck-agent`, Sunshine, `v100-tune-queue` |
| Image names and their sha256 | `/etc/gpuoc/images`, `vbo.sh` | `*_x1597_o150_sec.bin` |
| Temperature limits | `gpuoc-guard.service`, `tempguard.py` (`TG_*`) | trip at 83 C; throttle (SM 900 MHz) at 80 C; trip after an hour at >= 75 C |
| Room temperature reference | `tempguard.py` | the idle display GPU (GTX 750 Ti at `0000:25:00.0`), else the board's SYSTIN sensor |
| Known-bad HBM clocks | `/etc/hbm-known-fail.conf` | per card, from your own tests |

The VBIOS offsets in `build_xbar_payload.py` and the register values in `k6pb/` and `stage2.py` were read from these two
VBIOS versions. The script asserts the original values and stops if your image differs; do the same for any value you reuse.

## License

MIT for this repository's own code ([LICENSE](LICENSE)). `v100-unlock/` keeps its own MIT license and notice.
Third-party work and references are listed in [NOTICE](NOTICE).

---

## 日本語

Linux で NVIDIA Tesla V100 PCIe 32GB と Tesla PG500-216（どちらも GV100）をオーバークロックするツール一式です。
次の 4 つでできています。

- RAM 上に載せる VBIOS の上書き（VF カーブのオフセットと、XBAR/SYS のクロック上限の引き上げ）
- 動作中の HBM2 のメモリクロックの変更
- HBM2 のタイミングの変更
- 温度・Xid・ECC の監視（異常なら定格のクロックに戻す）

> [!WARNING]
> GPU のレジスタを直接書き、書き換えた VBIOS をドライバに読み込ませます。GPU が固まる、VRAM のデータが壊れる、
> ECC の 2 ビットエラー（DBE）が出る、といったことが起こりえます。DBE が出ると、カードはその VRAM のページを
> InfoROM に**恒久的に**使用停止として記録します。壊れてもよいハードウェアでだけ使ってください。保証はありません
> （[LICENSE](LICENSE)）。

### 位置づけ: 参考実装（そのまま使うパッケージではない）

1 台の機械で実際に動いているツールをそのまま収めたものです。試したのはその機械だけで、書き換えずに他の機械では
動きません（[機械に合わせて書き換える箇所](#機械に合わせて書き換える箇所)）。実例として読んでください。

| | 試した環境 |
|---|---|
| カード | Tesla V100-PCIE-32GB（VBIOS 88.00.7E.00.03）、Tesla PG500-216（VBIOS 88.00.9C.00.01） |
| OS | Ubuntu 26.04.1 LTS、カーネル 7.0.0-44-generic |
| ドライバ | NVIDIA 580.196.07（プロプライエタリのカーネルモジュール。RM の `vbios` レジストリによる上書きを使う） |
| ツール | CUDA 12.4（nvcc 12.4.131）、Python 3.14、Rust 1.100 |

起動のたびに作る形（**o150** と呼ぶ）:

| | 定格 | o150 |
|---|---|---|
| VBIOS | 書き込まれているもの | RAM 上で上書き。VF カーブ +150 MHz、XBAR/SYS/NVD の上限を引き上げ（`*_o150_sec.bin`） |
| SM の最大クロック | 1380 MHz | 1590 MHz |
| HBM2 のクロック | 877.5 MHz（V100）/ 1107 MHz（PG500） | 2 枚とも NDIV 97 = 1309.5 MHz |
| HBM2 のタイミング（V100） | VBIOS のまま | 「k6」の状態。13 個のタイミングのレジスタ（FBPA の CONFIG 行とモードレジスタ）を k4 → k5 → k6 の段で書き換える |
| ECC | オン | オン |

カードのフラッシュには何も書きません。VBIOS の上書きも HBM の設定も RAM 上にだけあるので、再起動すると、
起動の手順がもう一度当てない限り定格のクロックに戻ります。

### 動き方

`/etc/gpuoc/always` があるあいだ、`gpuoc-boot.service` が起動のたびに [gpuoc/sr/gpuocboot.sh](gpuoc/sr/gpuocboot.sh) を動かします。

1. [vbo.sh](gpuoc/sr/vbo.sh) `swap`: V100 の像をドライバの `vbios` レジストリ（`/proc/driver/nvidia/registry`）に書き、
   その像でカードを初期化し直す。
2. [fastboot.sh](gpuoc/sr/fastboot.sh):
   - 「S-R」（[sr.sh](gpuoc/sr/sr.sh)、[srbar.py](gpuoc/sr/srbar.py)）: V100 を nvidia から外し、セカンダリバスをリセットし、
     BAR0 経由でスクラッチのレジスタ（`0x0015B4`）を 1 つ書いてから、もう一度 nvidia に結び付ける。
     VBIOS の devinit がその値を読んで HBM の PLL の係数を高めに設定する（POST はドライバの最初の open で走る）。
   - k6 の HBM タイミング（[k6pb/m5a.sh](gpuoc/k6pb/m5a.sh)）と、V100 の HBM を NDIV 97 に（`v100-unlock`）。
   - [stage3.py](gpuoc/stage3.py) `verify-at sd 97` で、タイミングのレジスタと HBM のクロックを読み戻し、期待する状態と比べる。
3. [vbo.sh](gpuoc/sr/vbo.sh) `pgswap`: PG500 にも同じ上書き。
4. PG500 の HBM を NDIV 97 に。
5. 2 枚とも [hbmcheck](gpuoc/hbmcheck.cu)（カード全体に 3 回のパターン試験を並行で。熱くなったら止める）。
6. 運用へ: LLM のサーバーのユニットを起動し、`gpuoc-guard.service`（[tempguard.py](gpuoc/sr/tempguard.py)）が温度・Xid の行・
   ECC のカウンタを監視する。発動すると、クロックを絞るかカードを止め、`/var/lib/gpuoc/hold` を書く。

失敗したとき: 試みは毎回 `/var/lib/gpuoc` に記録します。失敗した、または途中で切れた試みがあると、次の起動は定格のクロックで
運用します。2 回続けて失敗したとき、パターン試験でエラーが出たとき、監視が発動したときは `hold` を書き、`hold` を
片付けるまで、どの起動も定格のクロックのままにします。`gpuoc-check.timer` は 1 日 1 回、サーバーが空いているときに
[gpuoccheck.sh](gpuoc/sr/gpuoccheck.sh) でパターン試験を繰り返します。

[hbm-oc/](hbm-oc/hbm-oc) は前に使っていた単体のサービスです。`v100-unlock` で HBM のクロックを上げるだけで、ECC の
カウンタが 1 つでも増えたカードは起動時のクロックに戻します。

### 構成

| 場所 | 入れる先 | 中身 |
|---|---|---|
| [v100-unlock/](v100-unlock/Cargo.toml) | `/usr/local/sbin/v100-unlock` | BAR0 経由で HBM2 の PLL（NDIV）を変え、読み戻して確かめる。FBR RAM Downloader（MIT）に手を加えたもの |
| [gpuoc/](gpuoc/sr/gpuocboot.sh) | `/opt/gpuoc`（スクリプト中の `$H`） | 起動の手順、温度などの監視、パターン試験 |
| [gpuoc/vbios/build_xbar_payload.py](gpuoc/vbios/build_xbar_payload.py) | 実機の外で実行 | **自分のカード**から吸い出した VBIOS をもとに、上書き用の像を作る |
| [systemd/](systemd/gpuoc-boot.service) | `/etc/systemd/system/` | `gpuoc-boot`・`gpuoc-guard`・`gpuoc-check` のユニットと drop-in |
| [hbm-oc/](hbm-oc/hbm-oc) | `/usr/local/sbin/hbm-oc`、`/etc/hbm-oc.conf`、`/etc/hbm-known-fail.conf` | ECC の監視付きの単体の HBM オーバークロック |
| [examples/etc/gpuoc/](examples/etc/gpuoc/images) | `/etc/gpuoc/` | 読み込む像の名前と、想定する ECC のモード |

ビルドの手順は英語の節の「Build」と同じです。

### 含めていないもの

- **VBIOS の像と吸い出したもの。** NVIDIA の著作物のファームウェアです。自分のカードから吸い出し（`prom-<bus>.bin`、1 MiB）、
  `build_xbar_payload.py <吸い出し> <出力> 1597 <VF のオフセット MHz> sec` で像を作って `$H/vbios/` に置き、`vbo.sh` の先頭の
  sha256 の一覧を自分の像のものに書き換えてください。`vbo.sh` は一覧に無い像を受け付けません。
- `hbmcheck-diag` と LLM の参照の答え（`llm-n82a.jsonl`）。試験用の下位コマンド `vbo.sh pghbm` と `vbo.sh llm` / `pgllm` だけが使います。
- 起動の手順が呼ぶ電力とファンの管理（`v100-ctl`・`v100-phase`・`v100-tune`）とその HBM の「park」の部品
  （監視が発動したときに呼ぶ `hbm-raise` と `/run/v100-park.hold`）、LLM のサーバーそのもの。

### 機械に合わせて書き換える箇所

| 何を | どこで | この機械の値 |
|---|---|---|
| PCI のアドレス | `gpuocboot.sh`・`gpuoccheck.sh`・`vbo.sh`・`fastboot.sh`・`stage2*.py/sh`・`hbm-oc.conf` | V100 `0000:23:00.0`、PG500 `0000:2d:00.0`、表示用の GPU `0000:25:00.0` |
| GPU の UUID | `v100-postboot.sh` | ダミーの値（`nvidia-smi -L` で調べる） |
| 置き場所と実行ユーザー | すべてのスクリプトとユニット | `/opt/gpuoc`、ユーザー `gpuoc`（CUDA の試験を一般ユーザーで動かす） |
| 手順の後に起動する LLM のサーバーのユニット | `gpuocboot.sh`（`U4`）・`tempguard*`・`stage2-ecc.sh` | `llama-server`、`llama-server-fn`、`llama-server-tp`、`llama-server-pg` |
| 要求の振り分け役が読む保守中の印 | `gpuocboot.sh`・`gpuoccheck.sh`・`stage2-ecc.sh` | `/var/lib/gpu-maint` |
| 手順が止める・確かめる他のプログラム | `fastboot.sh`・`vbo.sh`・`sr.sh` | `hostdeck-agent`、Sunshine、`v100-tune-queue` |
| 像の名前と sha256 | `/etc/gpuoc/images`・`vbo.sh` | `*_x1597_o150_sec.bin` |
| 温度のしきい値 | `gpuoc-guard.service`・`tempguard.py`（`TG_*`） | 83 °C で発動、80 °C で絞る（SM 900 MHz）、75 °C 以上が 1 時間続くと発動 |
| 室温の参照 | `tempguard.py` | 空いている表示用の GPU（`0000:25:00.0` の GTX 750 Ti）、無ければマザーボードの SYSTIN |
| 失敗した HBM のクロック | `/etc/hbm-known-fail.conf` | カードごとに、自分の試験の結果で書く |

`build_xbar_payload.py` の VBIOS 内の位置と、`k6pb/`・`stage2.py` のレジスタの値は、上の 2 つの VBIOS のバージョンから読んだものです。
スクリプトは元の値を確かめ、像が違えば止まります。値を流用するときは、同じように確かめてください。

### ライセンス

このリポジトリのコードは MIT です（[LICENSE](LICENSE)）。`v100-unlock/` は元の MIT のライセンスと表示をそのまま持ちます。
他者の成果と参照した資料は [NOTICE](NOTICE) にまとめています。
