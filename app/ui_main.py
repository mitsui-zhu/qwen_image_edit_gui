import os
import sys
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QTextEdit,
    QFileDialog, QMessageBox, QComboBox,
    QGroupBox, QFormLayout, QListWidget, QListWidgetItem, QSpinBox, QCheckBox
)

from .config_store import load_config, save_config
from .run_io import create_run_dir, save_json, append_text, copy_input_images
from .utils import file_to_data_url, is_http_url, clamp_int, parse_size
from .dashscope_qwen_edit_client import call_sync, extract_image_urls, download_images


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Qwen 图像编辑（Qwen-Image-Edit）")

        self.cfg = load_config()
        self.local_images: list[str] = []
        self.image_inputs: list[str] = []  # url or dataurl

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        # ===== Config =====
        g_cfg = QGroupBox("配置")
        f_cfg = QFormLayout(g_cfg)

        self.ed_api = QLineEdit()
        self.ed_api.setEchoMode(QLineEdit.Password)
        self.ed_api.setText((self.cfg.get("api_key", "") or "").strip())

        btn_toggle = QPushButton("显示/隐藏")
        btn_toggle.clicked.connect(self.toggle_api_visibility)

        row_key = QHBoxLayout()
        row_key.addWidget(self.ed_api)
        row_key.addWidget(btn_toggle)
        w_key = QWidget()
        w_key.setLayout(row_key)

        self.cb_region = QComboBox()
        self.cb_region.addItems(["cn-beijing", "sg"])
        self.cb_region.setCurrentText(self.cfg.get("region", "cn-beijing"))

        self.cb_model = QComboBox()
        # 文档提到 max 等同于 max-2026-01-16；plus 同理；edit 为基础版 [oai_citation:7‡阿里云帮助中心](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api?utm_source=chatgpt.com)
        self.cb_model.addItems([
            "qwen-image-edit-max",
            "qwen-image-edit-max-2026-01-16",
            "qwen-image-edit-plus",
            "qwen-image-edit-plus-2025-12-15",
            "qwen-image-edit-plus-2025-10-30",
            "qwen-image-edit",
        ])
        self.cb_model.setCurrentText(self.cfg.get("model", "qwen-image-edit-max"))
        self.cb_model.currentTextChanged.connect(self.on_model_changed)

        f_cfg.addRow("API Key", w_key)
        f_cfg.addRow("Region", self.cb_region)
        f_cfg.addRow("Model", self.cb_model)
        layout.addWidget(g_cfg)

        # ===== Images =====
        g_img = QGroupBox("输入图片（1~3 张；URL 或本地文件）")
        v_img = QVBoxLayout(g_img)

        row_btn = QHBoxLayout()
        btn_add_url = QPushButton("添加图片 URL")
        btn_add_url.clicked.connect(self.add_image_url)

        btn_add_local = QPushButton("选择本地图片")
        btn_add_local.clicked.connect(self.add_local_images)

        btn_remove = QPushButton("移除选中")
        btn_remove.clicked.connect(self.remove_selected)

        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(self.clear_all)

        row_btn.addWidget(btn_add_url)
        row_btn.addWidget(btn_add_local)
        row_btn.addWidget(btn_remove)
        row_btn.addWidget(btn_clear)
        row_btn.addStretch(1)
        v_img.addLayout(row_btn)

        self.list_images = QListWidget()
        self.list_images.currentItemChanged.connect(self.on_selected_image)
        v_img.addWidget(self.list_images)

        self.preview = QLabel("预览区（仅本地图片可预览）")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(180)
        self.preview.setStyleSheet("border: 1px solid #999;")
        v_img.addWidget(self.preview)

        layout.addWidget(g_img)

        # ===== Instruction =====
        g_txt = QGroupBox("编辑指令（必须只有 1 条 text）")
        f_txt = QFormLayout(g_txt)

        self.ed_text = QTextEdit()
        self.ed_text.setPlainText(self.cfg.get("text", "生成一张符合深度图的图像：一辆红色破旧自行车停在泥泞小路上，背景是茂密原始森林。"))

        self.ed_negative = QTextEdit()
        self.ed_negative.setPlainText(self.cfg.get("negative_prompt", "低分辨率、错误、最差质量、低质量、残缺、比例不良、模糊、噪点"))

        f_txt.addRow("text（必填）", self.ed_text)
        f_txt.addRow("negative_prompt（可选）", self.ed_negative)

        layout.addWidget(g_txt)

        # ===== Parameters =====
        g_param = QGroupBox("参数（全部可配置）")
        f_param = QFormLayout(g_param)

        self.sp_n = QSpinBox()
        self.sp_n.setRange(1, 6)
        self.sp_n.setValue(int(self.cfg.get("n", 2)))

        self.ed_size = QLineEdit()
        self.ed_size.setText(self.cfg.get("size", "1536*1024"))
        self.ed_size.setPlaceholderText("宽*高，例如 1536*1024（max/plus 才支持）")

        self.cb_prompt_extend = QCheckBox("prompt_extend")
        self.cb_prompt_extend.setChecked(bool(self.cfg.get("prompt_extend", True)))

        self.cb_watermark = QCheckBox("watermark（右下角 Qwen-Image）")
        self.cb_watermark.setChecked(bool(self.cfg.get("watermark", False)))

        self.ed_seed = QLineEdit()
        self.ed_seed.setText(str(self.cfg.get("seed", "")))
        self.ed_seed.setPlaceholderText("0~2147483647（留空=随机）")

        f_param.addRow("n（输出张数）", self.sp_n)
        f_param.addRow("size（可选）", self.ed_size)
        f_param.addRow("", self.cb_prompt_extend)
        f_param.addRow("", self.cb_watermark)
        f_param.addRow("seed（可选）", self.ed_seed)

        layout.addWidget(g_param)

        # ===== Run =====
        g_run = QGroupBox("运行与输出（自动保存结果与日志）")
        v_run = QVBoxLayout(g_run)

        self.lb_out = QLabel("默认输出到桌面：QwenImageEditRuns")
        v_run.addWidget(self.lb_out)

        row_run = QHBoxLayout()
        self.btn_run = QPushButton("开始生成")
        self.btn_run.clicked.connect(self.run_generate)

        self.btn_open = QPushButton("打开输出文件夹")
        self.btn_open.setEnabled(False)
        self.btn_open.clicked.connect(self.open_last_run_dir)

        row_run.addWidget(self.btn_run)
        row_run.addWidget(self.btn_open)
        row_run.addStretch(1)
        v_run.addLayout(row_run)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(180)
        v_run.addWidget(self.log)

        layout.addWidget(g_run)

        self.last_run_dir: Path | None = None
        self.resize(1100, 980)

        QTimer.singleShot(200, self.ensure_api_key_hint)
        self.on_model_changed(self.cb_model.currentText())

    # ---------- helpers ----------
    def toast(self, msg: str):
        self.log.append(msg)

    def toggle_api_visibility(self):
        self.ed_api.setEchoMode(QLineEdit.Normal if self.ed_api.echoMode() == QLineEdit.Password else QLineEdit.Password)

    def ensure_api_key_hint(self):
        if not self.ed_api.text().strip():
            QMessageBox.information(self, "提示", "请先粘贴 DashScope API Key。")

    def default_output_base(self) -> Path:
        return Path.home() / "Desktop" / "QwenImageEditRuns"

    def open_folder(self, path: str):
        try:
            if sys.platform.startswith("darwin"):
                subprocess.run(["open", path])
            elif os.name == "nt":
                os.startfile(path)  # type: ignore
            else:
                subprocess.run(["xdg-open", path])
        except Exception:
            pass

    def open_last_run_dir(self):
        if self.last_run_dir and self.last_run_dir.exists():
            self.open_folder(str(self.last_run_dir))

    # ---------- images ----------
    def refresh_image_list(self):
        self.list_images.clear()
        for i, item in enumerate(self.image_inputs, 1):
            tag = "URL" if is_http_url(item) else ("DATAURL" if item.startswith("data:") else "OTHER")
            self.list_images.addItem(QListWidgetItem(f"{i}. [{tag}] {item[:120]}{'...' if len(item)>120 else ''}"))

        if self.local_images:
            self.list_images.setCurrentRow(0)

    def add_image_url(self):
        from PySide6.QtWidgets import QInputDialog
        url, ok = QInputDialog.getText(self, "添加图片 URL", "请输入 http/https 图片 URL：")
        if not ok:
            return
        url = (url or "").strip()
        if not url:
            return
        if not is_http_url(url):
            QMessageBox.warning(self, "无效 URL", "仅支持 http/https URL。")
            return
        self.image_inputs.append(url)
        self.refresh_image_list()
        self.preview.setText("预览区（仅本地图片可预览）")

    def add_local_images(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择本地图片（最多3张）", str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif);;All files (*.*)"
        )
        if not files:
            return
        # 追加并裁剪到最多 3
        for p in files:
            if len(self.image_inputs) >= 3:
                break
            self.local_images.append(p)
            self.image_inputs.append(file_to_data_url(p))
        self.refresh_image_list()
        # show preview of first local file if available
        if self.local_images:
            self.show_preview(self.local_images[0])

    def remove_selected(self):
        idx = self.list_images.currentRow()
        if idx < 0 or idx >= len(self.image_inputs):
            return
        # 如果是本地 dataurl，对应 local_images 也移除一项（粗略按顺序）
        removed = self.image_inputs.pop(idx)
        if removed.startswith("data:") and self.local_images:
            # 尽量移除同位置的本地文件
            if idx < len(self.local_images):
                self.local_images.pop(idx)
            else:
                self.local_images.pop()
        self.refresh_image_list()
        self.preview.setText("预览区（仅本地图片可预览）")

    def clear_all(self):
        self.image_inputs = []
        self.local_images = []
        self.refresh_image_list()
        self.preview.setText("预览区（仅本地图片可预览）")

    def on_selected_image(self, cur: QListWidgetItem, _prev: QListWidgetItem):
        if not cur:
            return
        row = self.list_images.currentRow()
        # 仅本地文件可预览
        if 0 <= row < len(self.local_images):
            self.show_preview(self.local_images[row])
        else:
            self.preview.setText("预览区（仅本地图片可预览）")

    def show_preview(self, path: str):
        try:
            pix = QPixmap(path)
            if pix.isNull():
                self.preview.setText("无法预览")
                return
            self.preview.setPixmap(pix.scaledToHeight(180, Qt.SmoothTransformation))
        except Exception:
            self.preview.setText("无法预览")

    # ---------- params / validation ----------
    def on_model_changed(self, model: str):
        # qwen-image-edit 仅支持输出 1 张且不支持 size；max/plus 支持 n 1~6 + size [oai_citation:8‡阿里云帮助中心](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api?utm_source=chatgpt.com)
        if model == "qwen-image-edit":
            self.sp_n.setValue(1)
            self.sp_n.setEnabled(False)
            self.ed_size.setEnabled(False)
            self.cb_prompt_extend.setEnabled(False)
        else:
            self.sp_n.setEnabled(True)
            self.ed_size.setEnabled(True)
            self.cb_prompt_extend.setEnabled(True)

    def validate_all(self):
        api_key = self.ed_api.text().strip()
        if not api_key:
            raise ValueError("请先粘贴 API Key。")

        region = self.cb_region.currentText().strip()
        model = self.cb_model.currentText().strip()

        if not (1 <= len(self.image_inputs) <= 3):
            raise ValueError("输入图片数量必须为 1~3 张。")

        text = self.ed_text.toPlainText().strip()
        if not text:
            raise ValueError("text 不能为空（且仅能有 1 条）。")

        n = int(self.sp_n.value())
        if model == "qwen-image-edit" and n != 1:
            raise ValueError("qwen-image-edit 仅支持 n=1。")
        if model != "qwen-image-edit":
            n = clamp_int(n, 1, 6)

        size_str = self.ed_size.text().strip()
        if model == "qwen-image-edit":
            size_str = ""  # ignore
        else:
            if size_str:
                w, h = parse_size(size_str)
                # 文档：宽高均 [512,2048] [oai_citation:9‡阿里云帮助中心](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api?utm_source=chatgpt.com)
                if not (512 <= w <= 2048 and 512 <= h <= 2048):
                    raise ValueError("size 的宽和高必须都在 [512,2048]。")

        prompt_extend = bool(self.cb_prompt_extend.isChecked()) if model != "qwen-image-edit" else None
        watermark = bool(self.cb_watermark.isChecked())

        seed_text = self.ed_seed.text().strip()
        seed = None
        if seed_text:
            seed = int(seed_text)
            if not (0 <= seed <= 2147483647):
                raise ValueError("seed 取值范围为 0~2147483647。")

        negative_prompt = self.ed_negative.toPlainText().strip()

        return {
            "api_key": api_key,
            "region": region,
            "model": model,
            "images": list(self.image_inputs),
            "text": text,
            "n": n,
            "size": size_str,
            "prompt_extend": prompt_extend,
            "watermark": watermark,
            "seed": seed,
            "negative_prompt": negative_prompt,
        }

    def make_payload(self, p: dict) -> dict:
        # content: 1~3 image + 1 text（且必须只有 1 条 text） [oai_citation:10‡阿里云帮助中心](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api?utm_source=chatgpt.com)
        content = [{"image": img} for img in p["images"]]
        content.append({"text": p["text"]})

        payload = {
            "model": p["model"],
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": content
                    }
                ]
            },
            "parameters": {
                "n": p["n"],
                "watermark": p["watermark"],
            }
        }

        if p["negative_prompt"]:
            payload["parameters"]["negative_prompt"] = p["negative_prompt"]

        # max/plus 支持 size + prompt_extend [oai_citation:11‡阿里云帮助中心](https://help.aliyun.com/zh/model-studio/qwen-image-edit-api?utm_source=chatgpt.com)
        if p["model"] != "qwen-image-edit":
            if p["size"]:
                payload["parameters"]["size"] = p["size"]
            payload["parameters"]["prompt_extend"] = True if p["prompt_extend"] is None else bool(p["prompt_extend"])

        if p["seed"] is not None:
            payload["parameters"]["seed"] = p["seed"]

        return payload

    # ---------- run ----------
    def run_generate(self):
        try:
            p = self.validate_all()
        except Exception as e:
            QMessageBox.critical(self, "无法开始", str(e))
            return

        # remember
        self.cfg.update({
            "api_key": p["api_key"],
            "region": p["region"],
            "model": p["model"],
            "text": p["text"],
            "negative_prompt": p["negative_prompt"],
            "n": p["n"],
            "size": p["size"],
            "prompt_extend": (p["prompt_extend"] if p["prompt_extend"] is not None else ""),
            "watermark": p["watermark"],
            "seed": (p["seed"] if p["seed"] is not None else ""),
        })
        save_config(self.cfg)

        out_base = self.default_output_base()
        run_dir = create_run_dir(str(out_base))
        self.last_run_dir = run_dir
        self.btn_open.setEnabled(True)

        http_log = run_dir / "http.log"
        self.toast(f"输出目录：{run_dir}")

        # copy local files (optional)
        copy_input_images(run_dir, self.local_images)

        try:
            payload = self.make_payload(p)
            save_json(run_dir / "request.json", payload)

            self.toast("请求生成中...")
            code, resp, headers = call_sync(p["api_key"], p["region"], payload)
            append_text(http_log, f"POST sync status={code}\nheaders={headers}\n\n")

            if not isinstance(resp, dict):
                save_json(run_dir / "response_raw.json", {"raw": resp})
                raise RuntimeError("接口返回非 JSON，请查看 response_raw.json / http.log")

            save_json(run_dir / "response.json", resp)

            urls = extract_image_urls(resp)
            if not urls:
                QMessageBox.warning(self, "未出图", f"响应已保存：{run_dir}/response.json")
                self.open_folder(str(run_dir))
                return

            self.toast(f"下载结果图片（{len(urls)} 张）...")
            saved = download_images(urls, str(run_dir))
            for s in saved:
                self.toast(f"已保存：{s}")

            QMessageBox.information(self, "完成", f"已生成 {len(saved)} 张图片：\n{run_dir}")
            self.open_folder(str(run_dir))

        except Exception as e:
            self.toast(f"ERROR: {e}")
            QMessageBox.critical(self, "失败", f"{e}\n\n请求与日志已保存到：\n{run_dir}")
            self.open_folder(str(run_dir))