import sys
import time
import os
import itertools
import json
import importlib
import random


def _migrate_range(val, default_min, default_max):
    """迁移旧配置的单值为 [min, max] 范围格式"""
    if isinstance(val, (int, float)):
        return [float(val), float(val)]
    if isinstance(val, list) and len(val) == 2:
        return val
    return [default_min, default_max]


def _resolve_data_dir(config_path: str) -> str:
    """解析用户数据目录：与 config_path 同目录，确保可写。
    PyInstaller 打包后 cwd 可能不可写，所以用 config 同目录作为基准；不可写时退回到 AppData。"""
    cfg_dir = os.path.dirname(os.path.abspath(config_path)) or "."
    try:
        os.makedirs(cfg_dir, exist_ok=True)
        # 试写一个临时文件确认可写
        probe = os.path.join(cfg_dir, ".easychat_write_probe")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.unlink(probe)
        return cfg_dir
    except OSError:
        # config 目录不可写时退回到用户 AppData
        fallback = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        os.makedirs(fallback, exist_ok=True)
        return fallback

from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
from module import *
from llm_client import mask_api_key, sanitize_error_msg  # noqa: E402
from wechat_locale import WeChatLocale
from versions import VERSIONS, get_version_labels, get_default_version


def _load_wechat_class(version_label: str):
    """根据版本标签动态加载对应的 WeChat class"""
    module_path = VERSIONS[version_label]
    module = importlib.import_module(module_path)
    return module.WeChat


class WechatGUI(QWidget):

    def __init__(self):
        super().__init__()

        # 读取之前保存的配置文件，如果没有则新建一个
        self.config_path = "wechat_config.json"
        if os.path.exists(self.config_path):
            with open(self.config_path, "r", encoding="utf-8") as r:
                self.config = json.load(r)

        else:
            # 默认配置
            self.config = {
                "settings": {
                    "wechat_path": "",
                    "send_interval": [0.0, 0.0],
                    "search_wait": [0.3, 0.3],
                    "system_version": get_default_version(),
                    "language": "zh-CN",
                    "wechat_hotkey": "{Ctrl}{Alt}w",
                },
                "contacts": [],
                "messages": [],
                "schedules": [],
            }
            self.save_config()

        # 迁移旧配置的单值为范围格式
        self.config["settings"]["send_interval"] = _migrate_range(
            self.config["settings"].get("send_interval", 0), 0.0, 0.0)
        self.config["settings"]["search_wait"] = _migrate_range(
            self.config["settings"].get("search_wait", 0.3), 0.3, 0.3)

        # 自动回复配置（首次生成时补默认值）
        if "auto_reply" not in self.config:
            self.config["auto_reply"] = {
                "enabled": False,
                "poll_interval": 2.0,
                "cooldown_seconds": 5.0,
                "rules": [],
                "llm": {
                    "enabled": False,
                    "api_key": "",
                    "base_url": "https://api.openai.com/v1",
                    "model": "gpt-4o-mini",
                    "system_prompt": "你是一个友善的微信助手，收到用户消息后给出一个简短、友好的自动回复。",
                    "temperature": 0.7,
                    "max_tokens": 512,
                },
            }
            self.save_config()

        version_label = self.config["settings"].get("system_version", get_default_version())
        WeChat = _load_wechat_class(version_label)
        self.wechat = WeChat(
            path=self.config["settings"]["wechat_path"],
            locale=self.config["settings"]["language"],
        )
        self.wechat.search_wait = self.config["settings"]["search_wait"]
        self.wechat.hotkey = self.config["settings"].get("wechat_hotkey", "{Ctrl}{Alt}w")
        self.clock = ClockThread()
        # 连接定时任务错误信号到弹窗函数
        self.clock.error_signal.connect(self.show_clock_error)

        # 自动回复线程
        self.auto_reply_thread = AutoReplyThread()
        self.auto_reply_thread.poll_interval = self.config["auto_reply"].get("poll_interval", 2.0)
        self.auto_reply_thread.cooldown_seconds = self.config["auto_reply"].get("cooldown_seconds", 60.0)
        self.auto_reply_thread.wechat = self.wechat
        self.auto_reply_thread.error_signal.connect(self.show_auto_reply_error)
        self.auto_reply_thread.status_signal.connect(self.show_auto_reply_status)
        # 记忆文件：与 config 同目录（确保可写）；不可写时回退到 AppData
        self.data_dir = _resolve_data_dir(self.config_path)
        self.memory_file = os.path.join(self.data_dir, "llm_memory.json")
        self.auto_reply_thread.set_memory_file(self.memory_file)
        # 线程自然退出（含 Ctrl+Alt+Q 中断）时同步 UI 状态
        self.auto_reply_thread.finished.connect(self.on_auto_reply_stopped)
        # 注入 LLM 配置
        self.auto_reply_thread.update_llm_config(self.config["auto_reply"].get("llm"))

        # 发消息的用户列表
        self.contacts = []

        # 初始化图形界面
        self.initUI()

        # 判断全局热键是否被按下
        self.hotkey_pressed = False
        keyboard.add_hotkey('ctrl+alt+q', self.hotkey_press)
        
        # 自动打开提示
        self.show_wechat_update_notice()

    # 根据当前配置重新实例化 self.wechat，并更新 clock 引用
    def _reinit_wechat(self):
        version_label = self.config["settings"].get("system_version", get_default_version())
        WeChat = _load_wechat_class(version_label)
        self.wechat = WeChat(
            path=self.config["settings"]["wechat_path"],
            locale=self.config["settings"]["language"],
        )
        self.wechat.search_wait = self.config["settings"]["search_wait"]
        self.wechat.hotkey = self.config["settings"].get("wechat_hotkey", "{Ctrl}{Alt}w")
        # prevent_func 持有的是绑定方法引用，版本切换后必须重新绑定
        if hasattr(self, "clock"):
            self.clock.prevent_func = self.wechat.prevent_offline
        # 自动回复线程同样要重新绑定新引擎
        if hasattr(self, "auto_reply_thread"):
            self.auto_reply_thread.wechat = self.wechat
    
    # 显示微信打开方式变更提示
    def show_wechat_open_notice(self):
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Information)
        msg_box.setWindowTitle("重要提示")
        msg_box.setText("更新说明")
        msg_box.setInformativeText(
            "由于微信版本更新，我们现在使用微信内置的快捷键来打开/隐藏微信窗口，请确保你的微信打开快捷键为Ctrl+Alt+w。具体查看方式为“设置”->“快捷键”->“显示/隐藏窗口”\n\n"
            "⚠️ 注意事项：\n"
            "• 如果微信已经打开且在前台，再次按快捷键会导致微信窗口被隐藏\n"
            "• 为避免此问题，建议在使用定时发送功能前，先手动关闭或最小化微信窗口\n"
            "• 这样可以确保程序能够正常打开微信并发送消息\n\n"
        )
        msg_box.setStandardButtons(QMessageBox.Ok)
        msg_box.exec_()
    
    def show_wechat_update_notice(self):
        # 跳过模式：环境变量 SKIP_NOTICE=1 时直接返回，让程序继续到主循环
        import os
        if os.environ.get("AUTO_WECHAT_SKIP_NOTICE") == "1":
            print("[AUTO] 跳过启动提示框（环境变量生效）", flush=True)
            return

        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Information)
        msg_box.setWindowTitle("重要提示")
        msg_box.setText("使用说明")
        msg_box.setInformativeText(
            "为了确保程序能正常运行,请务必先打开电脑的讲述人模式，然后重启微信.在确认程序可以运行后，关闭讲述人模式即可.\n"
            "注意，判断讲述人模式是否起效可以尝试点击微信内部的各个按钮，查看讲述人模式的方框是否能够在内部显示，如果可以则说明起效了。"
        )
        msg_box.setStandardButtons(QMessageBox.Ok)
        msg_box.exec_()

    # 保存当前的配置
    def save_config(self):
        with open(self.config_path, "w", encoding="utf8") as w:
            json.dump(self.config, w, indent=4, ensure_ascii=False)

    def hotkey_press(self):
        print("hotkey pressed")
        self.hotkey_pressed = True
        # Ctrl+Alt+Q 同步停止自动回复线程
        if hasattr(self, "auto_reply_thread") and self.auto_reply_thread.isRunning():
            self.auto_reply_thread.should_stop = True

    # 显示定时任务错误弹窗
    def show_clock_error(self, error_msg):
        """当定时任务执行出错时显示弹窗提示用户"""
        # 更新界面状态为未开始
        self.clock_info.setProperty("role", "danger")
        self._restyle(self.clock_info)
        self.clock_info.setText("定时发送（运行出错，已暂停）")
        # 弹出错误提示
        QMessageBox.critical(self, "定时任务执行错误", error_msg)

    # 自动回复：错误弹窗（先脱敏再弹窗，避免 key 出现在对话框里）
    def show_auto_reply_error(self, error_msg):
        if hasattr(self, "auto_reply_info"):
            self.auto_reply_info.setProperty("role", "danger")
            self._restyle(self.auto_reply_info)
            self.auto_reply_info.setText("自动回复（发生错误，已暂停）")
        # 取当前 LLM 配置里的 api_key，用于从错误消息里剥离
        try:
            llm_cfg = (self.config.get("auto_reply", {}) or {}).get("llm", {}) or {}
            api_key = llm_cfg.get("api_key", "")
        except Exception:
            api_key = ""
        safe_msg = sanitize_error_msg(error_msg, api_key)
        QMessageBox.critical(self, "自动回复错误", safe_msg)

    # 自动回复：状态更新
    def show_auto_reply_status(self, status_msg):
        if hasattr(self, "auto_reply_status_log"):
            self.auto_reply_status_log.append(status_msg)

    # 自动回复：线程停止后由 GUI 端做 UI 复位
    def on_auto_reply_stopped(self):
        if hasattr(self, "auto_reply_btn"):
            self.auto_reply_btn.setProperty("role", "success")
            self._restyle(self.auto_reply_btn)
            self.auto_reply_btn.setText("启动自动回复")
        if hasattr(self, "auto_reply_info"):
            self.auto_reply_info.setProperty("role", "hint")
            self._restyle(self.auto_reply_info)
            self.auto_reply_info.setText("自动回复（未启动）")
        self.config["auto_reply"]["enabled"] = False
        self.save_config()

    def _restyle(self, widget):
        """重新读取样式（用于修改 dynamic property 后）"""
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    # 选择用户界面的初始化（返回 QGroupBox）
    def init_choose_contacts(self):
        # 在联系人有变化后更新配置文件
        def update_contacts():
            contacts = []
            for i in range(self.contacts_view.count()):
                contacts.append(self.contacts_view.item(i).text())

            self.config["contacts"] = contacts
            self.save_config()

        # 读取联系人列表并保存
        def save_contacts():
            # 先弹出一个提示词告诉用户这个提取并不保证可靠，因为微信组织信息的方式本身就有歧义
            QMessageBox.information(self, "注意", "提取联系人列表功能并不保证完全可靠，因为微信组织信息的方式本身就有歧义。"
                                                  "如果想要提取更可靠，请不需要在给用户的备注和设置的分组标签里面加空格。")

            path = QFileDialog.getSaveFileName(self, "保存联系人列表", "contacts.csv", "表格文件(*.csv)")[0]
            if not path == "":
                contacts = self.wechat.find_all_contacts()
                contacts.to_csv(path, index=False, encoding='utf_8_sig')
                # with open(path, 'w', encoding='utf-8') as f:
                #     for contact in contacts:
                #         f.write(contact + '\n')

                QMessageBox.information(self, "保存成功", "联系人列表保存成功！")

        # 保存群聊列表
        def save_groups():
            path = QFileDialog.getSaveFileName(self, "保存群聊列表", "groups.txt", "文本文件(*.txt)")[0]
            if not path == "":
                contacts = self.wechat.find_all_groups()
                with open(path, 'w', encoding='utf-8') as f:
                    for contact in contacts:
                        f.write(contact + '\n')

                QMessageBox.information(self, "保存成功", "群聊列表保存成功！")

        # 读取联系人列表并加载
        def load_contacts():
            path = QFileDialog.getOpenFileName(self, "加载联系人列表", "", "文本文件(*.txt)")[0]
            if not path == "":
                with open(path, 'r', encoding='utf-8') as f:
                    for line in f.readlines():
                        self.contacts_view.addItem(f"{self.contacts_view.count()+1}:{line.strip()}")

                update_contacts()
                QMessageBox.information(self, "加载成功", "联系人列表加载成功！")

        # 增加用户列表信息
        def add_contact():
            name_list, ok = QInputDialog.getText(self, '添加用户', '输入添加的用户名(可添加多个人名，用英文逗号,分隔):')
            if ok:
                if name_list != "":
                    names = name_list.split(',')
                    for name in names:
                        id = f"{self.contacts_view.count() + 1}"
                        self.contacts_view.addItem(f"{id}:{str(name).strip()}")
                    update_contacts()

        # 删除用户信息
        def del_contact():
            # 删除选中的用户
            for i in range(self.contacts_view.count()-1, -1, -1):
                if self.contacts_view.item(i).isSelected():
                    self.contacts_view.takeItem(i)

            # 为所有剩余的用户重新编号
            for i in range(self.contacts_view.count()):
                self.contacts_view.item(i).setText(f"{i+1}:{self.contacts_view.item(i).text().split(':')[1]}")

            update_contacts()

        group = QGroupBox("待发送用户")
        hbox = QHBoxLayout(group)
        hbox.setSpacing(10)

        # 左边的用户列表
        self.contacts_view = MyListWidget()
        # 加载配置文件里保存的用户
        for contact in self.config["contacts"]:
            self.contacts_view.addItem(contact)

        self.clock.contacts = self.contacts_view
        for name in self.contacts:
            self.contacts_view.addItem(name)

        hbox.addWidget(self.contacts_view, 1)

        # 右边的按钮界面（统一尺寸竖排）
        vbox = QVBoxLayout()
        vbox.setSpacing(6)

        save_btn = QPushButton("保存好友列表")
        save_btn.clicked.connect(save_contacts)
        save_group_btn = QPushButton("保存群聊列表")
        save_group_btn.clicked.connect(save_groups)
        load_btn = QPushButton("导入用户 TXT")
        load_btn.clicked.connect(load_contacts)
        add_btn = QPushButton("新增联系人")
        add_btn.clicked.connect(add_contact)
        del_btn = QPushButton("移除联系人")
        del_btn.clicked.connect(del_contact)

        vbox.addWidget(save_btn)
        vbox.addWidget(save_group_btn)
        vbox.addWidget(load_btn)
        vbox.addWidget(add_btn)
        vbox.addWidget(del_btn)
        vbox.addStretch(1)
        hbox.addLayout(vbox)

        return group

    # 定时功能界面的初始化
    def init_clock(self):
        # 在定时列表有变化后更新配置文件
        def update_schedules():
            schedules = []
            for i in range(self.time_view.count()):
                schedules.append(self.time_view.item(i).text())

            self.config["schedules"] = schedules
            self.save_config()
            
        # 按钮响应：增加时间
        def add_contact():
            inputs = [
                "注：在每一个时间输入框内都可以使用英文逗号“,“来一次性区分多个数值进行多次定时。\n(例：分钟框输入 10,20,30,40)",
                "月 (1~12)",
                "日 (1~31)",
                "小时（0~23）",
                "分钟 (0~59)",
                "发送信息的起点（从哪一条开始发）",
                "发送信息的终点（到哪一条结束，包括该条）",
            ]

            # 设置默认值为当前时间
            local_time = time.localtime(time.time())
            default_values = [
                str(local_time.tm_year),
                str(local_time.tm_mon),
                str(local_time.tm_mday),
                str(local_time.tm_hour),
                str(local_time.tm_min),
                "",
                "",
            ]

            dialog = MultiInputDialog(inputs, default_values)
            if dialog.exec_() == QDialog.Accepted:
                year, month, day, hour, min, st, ed = dialog.get_input()
                if year == "" or month == "" or day == "" or hour == "" or min == "" or st == "" or ed == "":
                    QMessageBox.warning(self, "输入错误", "输入不能为空！")
                    return

                else:
                    year_list = [y.strip() for y in year.split(',')]
                    month_list = [m.strip() for m in month.split(',')]
                    day_list = [d.strip() for d in day.split(',')]
                    hour_list = [h.strip() for h in hour.split(',')]
                    min_list = [m.strip() for m in min.split(',')]

                    for year, month, day, hour, min in itertools.product(year_list, month_list, day_list, hour_list, min_list):
                        input = f"{year} {month} {day} {hour} {min} {st}-{ed}"
                        self.time_view.addItem(input)
                    
                    update_schedules()

        # 按钮响应：删除时间
        def del_contact():
            for i in range(self.time_view.count() - 1, -1, -1):
                if self.time_view.item(i).isSelected():
                    self.time_view.takeItem(i)
            
            update_schedules()

        # 按钮响应：开始定时
        def start_counting():
            if self.clock.time_counting is True:
                return
            else:
                self.clock.time_counting = True

            self.clock_info.setProperty("role", "success")
            self._restyle(self.clock_info)
            self.clock_info.setText("定时发送（运行中 ✔）")
            self.clock.start()

        # 按钮响应：结束定时
        def end_counting():
            self.clock.time_counting = False
            self.clock_info.setProperty("role", "hint")
            self._restyle(self.clock_info)
            self.clock_info.setText("定时发送（未开始）")

        # 按钮相应：开启防止自动下线。开启后每隔一小时自动点击微信窗口，防止自动下线
        def prevent_offline():
            if self.clock.prevent_offline is True:
                self.clock.prevent_offline = False
                self.prevent_btn.setChecked(False)
                self.prevent_btn.setText("防掉线  ·  当前：关闭")

            else:
                # 弹出提示框
                QMessageBox.information(self, "防止自动下线", "防止自动下线已开启！每隔一小时自动点击微信窗口，防"
                                                              "止自动下线。请不要在正常使用电脑时使用该策略。")

                self.clock.prevent_offline = True
                self.prevent_btn.setChecked(True)
                self.prevent_btn.setText("防掉线  ·  当前：开启 ✔")

        group = QGroupBox("定时发送  ·  防掉线")
        hbox = QHBoxLayout(group)
        hbox.setSpacing(10)

        # 左边的时间列表
        self.time_view = MyListWidget()
        # 加载配置文件里保存的用户
        for schedule in self.config["schedules"]:
            self.time_view.addItem(schedule)

        self.clock.clocks = self.time_view
        hbox.addWidget(self.time_view, 1)

        # 右边的按钮界面
        vbox = QVBoxLayout()
        vbox.setSpacing(6)

        self.clock_info = QLabel("定时发送（目前未开始）")
        vbox.addWidget(self.clock_info)

        add_btn = QPushButton("添加时间")
        add_btn.clicked.connect(add_contact)
        del_btn = QPushButton("删除时间")
        del_btn.clicked.connect(del_contact)

        # 启动 / 停止定时 用 Success 配色
        start_btn = QPushButton("开始定时")
        start_btn.setMinimumHeight(30)
        start_btn.setProperty("role", "success")
        start_btn.clicked.connect(start_counting)
        end_btn = QPushButton("结束定时")
        end_btn.clicked.connect(end_counting)

        # 防掉线用 Warning 配色
        prevent_btn = QPushButton("防掉线  ·  当前：关闭")
        prevent_btn.setCheckable(True)
        prevent_btn.setMinimumHeight(30)
        prevent_btn.setProperty("role", "warning")
        prevent_btn.clicked.connect(prevent_offline)

        vbox.addWidget(add_btn)
        vbox.addWidget(del_btn)
        vbox.addWidget(start_btn)
        vbox.addWidget(end_btn)
        vbox.addStretch(1)
        vbox.addWidget(prevent_btn)
        hbox.addLayout(vbox)

        # 保存引用用于 update 文本（prevent_btn / clock_info 已在前面命名）
        self.clock_status_label = self.clock_info
        self.clock_info.setProperty("role", "hint")

        return group

    # 自动回复界面的初始化
    def init_auto_reply(self):
        # 在规则列表有变化后更新配置文件
        def update_rules():
            rules = []
            for i in range(self.auto_reply_view.count()):
                rules.append(self.auto_reply_view.item(i).text())
            self.config["auto_reply"]["rules"] = rules
            self.save_config()

        # 添加规则
        def add_rule():
            inputs = [
                "联系人 / 群聊名称（必填，必须与微信里能搜到的字面名称一致）",
                "标签（可选，仅用于显示分组，例如：工作、朋友、家人）",
                "自动回复内容（必填；填 llm 触发 LLM 智能回复）",
                "自定义 Prompt（可选，覆盖全局系统提示词，仅当回复内容为 llm 时生效）",
            ]
            dialog = MultiInputDialog(inputs)
            if dialog.exec_() == QDialog.Accepted:
                contact, tag, reply, prompt = dialog.get_input()
                if contact.strip() == "" or reply.strip() == "":
                    QMessageBox.warning(self, "输入错误", "联系人和回复内容不能为空！")
                    return
                rank = self.auto_reply_view.count() + 1
                prompt_clean = prompt.strip()
                self.auto_reply_view.addItem(
                    f"{rank}:{contact.strip()}:{tag.strip()}:{reply.strip()}:{prompt_clean}"
                )
                update_rules()

        # 删除规则
        def del_rule():
            for i in range(self.auto_reply_view.count() - 1, -1, -1):
                if self.auto_reply_view.item(i).isSelected():
                    self.auto_reply_view.takeItem(i)
            # 重新编号
            for i in range(self.auto_reply_view.count()):
                txt = self.auto_reply_view.item(i).text()
                body = ":".join(txt.split(":")[1:])  # 去掉原 rank
                self.auto_reply_view.item(i).setText(f"{i + 1}:{body}")
            update_rules()

        # 启动 / 停止自动回复
        def toggle_auto_reply():
            if self.auto_reply_thread.isRunning():
                # 停止：发停止信号，UI 复位由 finished -> on_auto_reply_stopped 完成
                self.auto_reply_thread.should_stop = True
                self.auto_reply_thread.enabled = False
                self.auto_reply_thread.wait(2000)
            else:
                # 启动
                self.auto_reply_thread.enabled = True
                self.auto_reply_thread.should_stop = False
                self.auto_reply_thread.rules_view = self.auto_reply_view
                self.auto_reply_thread.cooldown_seconds = self.config["auto_reply"].get("cooldown_seconds", 60.0)
                self.auto_reply_thread.poll_interval = self.config["auto_reply"].get("poll_interval", 2.0)
                # 重置基线（重新启动时需要重新建立，否则启动前的消息会被忽略）
                self.auto_reply_thread._baseline_ready = False
                self.auto_reply_thread._last_seen = {}
                self.auto_reply_thread.start()
                self.auto_reply_btn.setProperty("role", "danger")
                self._restyle(self.auto_reply_btn)
                self.auto_reply_btn.setText("停止自动回复")
                self.auto_reply_info.setProperty("role", "success")
                self._restyle(self.auto_reply_info)
                self.auto_reply_info.setText("自动回复（运行中 ✔）")
                self.config["auto_reply"]["enabled"] = True
                self.save_config()

        # 间隔修改响应
        def change_poll_interval():
            val = poll_interval_spin.value()
            self.config["auto_reply"]["poll_interval"] = val
            self.auto_reply_thread.poll_interval = val
            self.save_config()

        def change_cooldown():
            val = cooldown_spin.value()
            self.config["auto_reply"]["cooldown_seconds"] = val
            self.auto_reply_thread.cooldown_seconds = val
            self.save_config()

        group = QGroupBox("自动回复")
        outer = QVBoxLayout(group)
        outer.setSpacing(10)

        # 左侧：规则列表  右侧：按钮 + 参数
        hbox = QHBoxLayout()
        hbox.setSpacing(10)

        # 左侧：规则列表
        self.auto_reply_view = MyListWidget()
        for rule in self.config["auto_reply"].get("rules", []):
            self.auto_reply_view.addItem(rule)
        self.auto_reply_thread.rules_view = self.auto_reply_view
        hbox.addWidget(self.auto_reply_view, 1)

        # 右侧：按钮 + 参数（紧凑双列布局）
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        self.auto_reply_info = QLabel("自动回复（未启动）")
        self.auto_reply_info.setProperty("role", "hint")
        right_layout.addWidget(self.auto_reply_info)

        # 启动 / 停止 + 添加 / 删除 一行两排
        btn_grid = QGridLayout()
        btn_grid.setSpacing(6)
        self.auto_reply_btn = QPushButton("启动自动回复")
        self.auto_reply_btn.setMinimumHeight(30)
        self.auto_reply_btn.setProperty("role", "success")
        self.auto_reply_btn.clicked.connect(toggle_auto_reply)
        add_btn = QPushButton("添加规则")
        add_btn.clicked.connect(add_rule)
        del_btn = QPushButton("删除规则")
        del_btn.clicked.connect(del_rule)
        btn_grid.addWidget(self.auto_reply_btn, 0, 0, 1, 1)
        btn_grid.addWidget(add_btn, 0, 1, 1, 1)
        btn_grid.addWidget(del_btn, 1, 0, 1, 2)
        right_layout.addLayout(btn_grid)

        # 轮询 + 冷却 一行（隐藏不显示）
        poll_interval_spin = MyDoubleSpinBox("轮询周期(s)")
        poll_interval_spin.spin_box.setRange(0.5, 30.0)
        poll_interval_spin.spin_box.setValue(self.config["auto_reply"].get("poll_interval", 2.0))
        poll_interval_spin.spin_box.valueChanged.connect(change_poll_interval)
        poll_interval_spin.setVisible(False)
        cooldown_spin = MyDoubleSpinBox("冷却(s)")
        cooldown_spin.spin_box.setRange(1.0, 3600.0)
        cooldown_spin.spin_box.setValue(self.config["auto_reply"].get("cooldown_seconds", 60.0))
        cooldown_spin.setVisible(False)
        cooldown_spin.spin_box.valueChanged.connect(change_cooldown)
        param_row = QHBoxLayout()
        param_row.setSpacing(8)
        param_row.addWidget(poll_interval_spin)
        param_row.addWidget(cooldown_spin)
        right_layout.addLayout(param_row)
        # 隐藏不显示
        poll_interval_spin.setVisible(False)
        cooldown_spin.setVisible(False)

        # 状态日志
        self.auto_reply_status_log = QTextEdit()
        self.auto_reply_status_log.setReadOnly(True)
        self.auto_reply_status_log.setMaximumHeight(140)
        right_layout.addWidget(QLabel("最近回复："))
        right_layout.addWidget(self.auto_reply_status_log)

        right_layout.addStretch(1)
        hbox.addWidget(right_widget, 1)
        outer.addLayout(hbox)

        # ── LLM 智能回复（紧凑左右双列） ──
        llm_group = QGroupBox("LLM 智能回复（规则回复内容填 llm 触发）")
        llm_outer = QHBoxLayout(llm_group)
        llm_outer.setSpacing(12)

        # 左列：开关 + Key + URL + 模型（4 行 Form）
        left_col = QFormLayout()
        llm_enable_cb = QCheckBox("启用 LLM 智能回复")
        llm_enable_cb.setChecked(
            self.config["auto_reply"].get("llm", {}).get("enabled", False)
        )
        left_col.addRow(llm_enable_cb)

        # ── 记忆设置行 ──
        mem_hbox = QHBoxLayout()
        mem_hbox.setSpacing(12)

        mem_enable_cb = QCheckBox("启用对话记忆")
        mem_enable_cb.setChecked(
            self.config["auto_reply"].get("llm", {}).get("memory_enabled", False)
        )
        mem_enable_cb.setToolTip(
            "开启后：短期记忆让模型记住最近几轮对话，长期记忆自动积累用户事实。"
        )
        mem_hbox.addWidget(mem_enable_cb)

        short_mem_label = QLabel("短期记忆轮数")
        short_mem_label.setToolTip("多轮对话上下文最多保留多少轮（每轮含用户+助手两条消息）。")
        mem_hbox.addWidget(short_mem_label)
        short_mem_spin = QSpinBox()
        short_mem_spin.setRange(1, 50)
        short_mem_spin.setSuffix(" 轮")
        short_mem_spin.setValue(
            self.config["auto_reply"].get("llm", {}).get("short_memory_rounds", 10)
        )
        short_mem_spin.setFixedWidth(90)
        mem_hbox.addWidget(short_mem_spin)
        mem_hbox.addStretch(1)

        mem_widget = QWidget()
        mem_widget.setLayout(mem_hbox)
        left_col.addRow(mem_widget)

        # 记忆状态标签（显示当前记忆统计）
        mem_stats_label = QLabel()
        mem_stats_label.setProperty("role", "hint")
        mem_stats_label.setWordWrap(True)
        mem_stats_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        left_col.addRow(mem_stats_label)

        llm_key_edit = QLineEdit()
        llm_key_edit.setEchoMode(QLineEdit.Password)
        llm_key_edit.setText(
            self.config["auto_reply"].get("llm", {}).get("api_key", "")
        )

        # key 安全行：显示/隐藏按钮 + 末 4 位提示
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        key_row.addWidget(llm_key_edit, 1)
        toggle_key_btn = QPushButton("显示")
        toggle_key_btn.setFixedWidth(56)
        toggle_key_btn.setCheckable(True)
        key_row.addWidget(toggle_key_btn)

        key_hint_label = QLabel()
        key_hint_label.setProperty("role", "hint")
        def _update_key_hint():
            k = llm_key_edit.text().strip()
            key_hint_label.setText(
                f"当前 Key: {mask_api_key(k)}"
                if k else "当前 Key: （未配置）"
            )
        key_row.addWidget(key_hint_label)
        _update_key_hint()

        key_row_widget = QWidget()
        key_row_widget.setLayout(key_row)
        left_col.addRow("API Key:", key_row_widget)

        def on_toggle_key(checked):
            llm_key_edit.setEchoMode(
                QLineEdit.Normal if checked else QLineEdit.Password
            )
            toggle_key_btn.setText("隐藏" if checked else "显示")
        toggle_key_btn.toggled.connect(on_toggle_key)
        # 不再次连 textChanged -> save_llm_config，下面已有统一绑定

        llm_url_edit = QLineEdit()
        llm_url_edit.setText(
            self.config["auto_reply"].get("llm", {}).get(
                "base_url", "https://api.openai.com/v1"
            )
        )
        left_col.addRow("API URL:", llm_url_edit)

        llm_model_edit = QLineEdit()
        llm_model_edit.setText(
            self.config["auto_reply"].get("llm", {}).get("model", "gpt-4o-mini")
        )
        left_col.addRow("模型:", llm_model_edit)

        # 右列：System Prompt + 温度 + max tokens
        right_col = QFormLayout()
        llm_sys_edit = QTextEdit()
        llm_sys_edit.setMaximumHeight(100)
        llm_sys_edit.setText(
            self.config["auto_reply"].get("llm", {}).get(
                "system_prompt",
                "你是一个友善的微信助手，收到用户消息后给出一个简短、友好的自动回复。"
            )
        )
        right_col.addRow(llm_sys_edit)

        llm_temp_spin = QDoubleSpinBox()
        llm_temp_spin.setRange(0.0, 2.0)
        llm_temp_spin.setSingleStep(0.1)
        llm_temp_spin.setDecimals(2)
        llm_temp_spin.setValue(
            self.config["auto_reply"].get("llm", {}).get("temperature", 0.7)
        )
        llm_max_spin = QSpinBox()
        llm_max_spin.setRange(64, 4096)
        llm_max_spin.setSingleStep(64)
        llm_max_spin.setValue(
            self.config["auto_reply"].get("llm", {}).get("max_tokens", 512)
        )
        param_lay = QHBoxLayout()
        param_lay.setSpacing(14)

        temp_label = QLabel("温度 Temperature")
        temp_label.setToolTip("控制回复的随机性。值越大越有创意、发散；值越小越稳定、保守。")
        param_lay.addWidget(temp_label)
        param_lay.addWidget(llm_temp_spin)

        temp_hint = QLabel("0=严谨刻板  2=天马行空")
        temp_hint.setProperty("role", "hint")
        param_lay.addWidget(temp_hint)

        param_lay.addSpacing(8)

        max_label = QLabel("最大长度 Max Tokens")
        max_label.setToolTip("单次回复最多生成的 token 数。约等于中文字数 × 1.5，过大可能变慢。")
        param_lay.addWidget(max_label)
        param_lay.addWidget(llm_max_spin)

        max_hint = QLabel("64≈几十字  4096≈长文")
        max_hint.setProperty("role", "hint")
        param_lay.addWidget(max_hint)

        param_lay.addStretch(1)
        param_widget = QWidget()
        param_widget.setLayout(param_lay)
        right_col.addRow(param_widget)

        llm_outer.addLayout(left_col, 1)
        llm_outer.addLayout(right_col, 1)

        # 保存 LLM 配置
        def save_llm_config():
            cfg = {
                "enabled": llm_enable_cb.isChecked(),
                "api_key": llm_key_edit.text(),
                "base_url": llm_url_edit.text(),
                "model": llm_model_edit.text(),
                "system_prompt": llm_sys_edit.toPlainText(),
                "temperature": llm_temp_spin.value(),
                "max_tokens": llm_max_spin.value(),
                "memory_enabled": mem_enable_cb.isChecked(),
                "short_memory_rounds": short_mem_spin.value(),
            }
            self.config["auto_reply"]["llm"] = cfg
            self.auto_reply_thread.update_llm_config(cfg)
            self.save_config()

        llm_key_edit.textChanged.connect(_update_key_hint)
        llm_key_edit.textChanged.connect(save_llm_config)
        llm_url_edit.textChanged.connect(save_llm_config)
        llm_model_edit.textChanged.connect(save_llm_config)
        llm_sys_edit.textChanged.connect(save_llm_config)
        llm_temp_spin.valueChanged.connect(save_llm_config)
        llm_max_spin.valueChanged.connect(save_llm_config)
        llm_enable_cb.stateChanged.connect(save_llm_config)
        mem_enable_cb.stateChanged.connect(save_llm_config)
        short_mem_spin.valueChanged.connect(save_llm_config)

        # 更新记忆统计标签
        def refresh_mem_stats():
            try:
                stats = self.auto_reply_thread.get_memory_stats()
                short = stats["short_rounds"]
                long = stats["long_facts"]
                mem_path = getattr(self, "memory_file", "未设置")
            except Exception:
                short, long = 0, 0
                mem_path = getattr(self, "memory_file", "未设置")
            main_text = (
                f"当前记忆：短期 {short} 轮 / 长期 {long} 条"
                if (short or long)
                else "当前无记忆（短期 0 轮 / 长期 0 条）"
            )
            mem_stats_label.setText(
                f"{main_text}\n记忆文件: {mem_path}"
            )
        refresh_mem_stats()

        # 清空记忆按钮
        btn_mem_layout = QHBoxLayout()
        btn_mem_layout.setSpacing(8)
        btn_clear_short = QPushButton("清空短期记忆")
        btn_clear_short.setToolTip("清空当前进程内的多轮对话上下文。长期记忆库不受影响。")
        btn_clear_short.setProperty("class", "secondary")
        btn_clear_short.setFixedHeight(34)
        btn_mem_layout.addWidget(btn_clear_short)

        btn_clear_long = QPushButton("清空长期记忆库")
        btn_clear_long.setToolTip("清空 llm_memory.json 中积累的所有用户事实。短期对话历史不受影响。")
        btn_clear_long.setProperty("class", "secondary")
        btn_clear_long.setFixedHeight(34)
        btn_mem_layout.addWidget(btn_clear_long)

        btn_clear_all = QPushButton("清空全部记忆")
        btn_clear_all.setToolTip("同时清空短期对话历史 + 长期用户事实库。")
        btn_clear_all.setProperty("class", "secondary")
        btn_clear_all.setFixedHeight(34)
        btn_mem_layout.addWidget(btn_clear_all)
        btn_mem_layout.addStretch(1)

        def _do_clear(which):
            if hasattr(self, "auto_reply_thread") and self.auto_reply_thread:
                if which == "short":
                    self.auto_reply_thread.clear_short_memory()
                elif which == "long":
                    self.auto_reply_thread.clear_long_memory()
                else:
                    self.auto_reply_thread.clear_all_memory()
                refresh_mem_stats()

        btn_clear_short.clicked.connect(lambda: _do_clear("short"))
        btn_clear_long.clicked.connect(lambda: _do_clear("long"))
        btn_clear_all.clicked.connect(lambda: _do_clear("all"))

        left_col.addRow(btn_mem_layout)

        # 把 LLM 拼到 group 顶部
        outer.addWidget(llm_group)

        return group

    # 发送消息内容界面的初始化
    def init_send_msg(self):        # 在发送消息有变化后更新配置文件
        def update_messages():
            messages = []
            for i in range(self.msg.count()):
                messages.append(self.msg.item(i).text())

            self.config["messages"] = messages
            self.save_config()

        # 从txt中加载消息内容
        def load_text():
            path = QFileDialog.getOpenFileName(self, "加载内容文本", "", "文本文件(*.txt)")[0]
            if not path == "":
                with open(path, 'r', encoding='utf-8') as f:
                    for line in f.readlines():
                        self.msg.addItem(f"{self.msg.count()+1}:text:{line.strip()}")

                QMessageBox.information(self, "加载成功", "内容文本加载成功！")

        # 增加一条文本信息
        def add_text():
            inputs = [
                "是否需要at他人(无则不填，有则填写所有你要at的人名，用英文逗号分隔。要at所有人就填写'所有人')",
                "请输入发送的文本内容(如果需要换行则输入\\n，例如你好\\n吃饭了吗？)",
                "请指定发送给哪些用户(1,2,3代表发送给前三位用户)，如需全部发送请忽略此项",
            ]
            dialog = MultiInputDialog(inputs)
            if dialog.exec_() == QDialog.Accepted:
                at, text, to = dialog.get_input()
                to = "all" if to == "" else to
                if text != "":
                    # 消息的序号
                    rank = self.msg.count() + 1

                    self.msg.addItem(f"{rank}:text:{to}:{at}:{str(text)}")
                    update_messages()

        # 增加一个文件
        def add_file():
            dialog = FileDialog()
            if dialog.exec_() == QDialog.Accepted:
                to, paths = dialog.get_input()
                to = "all" if to == "" else to
                if paths != "":
                    # 将多个文件路径按分号分隔
                    path_list = paths.split(";")
                    # 循环添加每个文件
                    for path in path_list:
                        path = path.strip()
                        if path != "":
                            self.msg.addItem(f"{self.msg.count()+1}:file:{to}:{str(path)}")
                    update_messages()

        # 删除一条发送的信息
        def del_content():
            # 删除选中的信息
            for i in range(self.msg.count() - 1, -1, -1):
                if self.msg.item(i).isSelected():
                    self.msg.takeItem(i)

            # 为所有剩余的信息重新设置编号
            for i in range(self.msg.count()):
                self.msg.item(i).setText(f"{i+1}:"+self.msg.item(i).text().split(':', 1)[1])

            update_messages()

        # 发送按钮响应事件
        def send_msg(gap=None, st=None, ed=None):
            # 在每次发送时进行初始化
            self.hotkey_pressed = False

            # 获取发送间隔范围
            interval_range = send_interval.get_range()

            try:
                # 如果未定义范围的开头和结尾，则默认发送全部信息
                if st is None:
                    st = 1
                    ed = self.msg.count()

                # 获得用户编号列表
                for user_i in range(self.contacts_view.count()):
                    # 等待随机间隔时间
                    time.sleep(random.uniform(interval_range[0], interval_range[1]))

                    rank, name = self.contacts_view.item(user_i).text().split(':', 1)
                    # For the first message, we need to search user
                    search_user = True

                    for msg_i in range(st - 1, ed):
                        # 如果全局热键被按下，则停止发送
                        if self.hotkey_pressed is True:
                            QMessageBox.warning(self, "发送失败", f"热键已按下，已停止发送！")
                            return

                        msg = self.msg.item(msg_i).text().replace("\\n", "\n")

                        _, type, to, content = msg.split(':', 3)
                        # 判断是否需要发送给该用户
                        if to == "all" or str(rank) in to.split(','):
                            # 判断为文本内容
                            if type == "text":
                                # 分出at的人和发送的文本内容
                                at_names, text = content.split(":", 1)
                                at_names = at_names.split(",")
                                result = self.wechat.send_msg(name, at_names, text, search_user)
                                if not result and search_user:
                                    # 联系人未找到，跳过该联系人的所有消息
                                    print(f"跳过无效联系人: {name}")
                                    break

                            # 判断为文件内容
                            elif type == "file":
                                self.wechat.send_file(name, content, search_user)

                            # 搜索用户只在第一次发送时进行
                            search_user = False

            except Exception as e:
                QMessageBox.warning(self, "发送失败", f"发送失败！请检查内容格式或是否有遗漏步骤！\n错误信息：{e}")
                return

        # 整体布局
        group = QGroupBox("发送内容")
        outer = QVBoxLayout(group)
        outer.setSpacing(10)

        info = QLabel("按顺序发送给「待发送用户」中的每个联系人")
        info.setProperty("role", "hint")
        outer.addWidget(info)

        hbox = QHBoxLayout()
        hbox.setSpacing(8)

        # 左：内容列表
        list_layout = QVBoxLayout()
        self.msg = MyListWidget()
        # 加载配置文件里保存的内容
        for message in self.config["messages"]:
            self.msg.addItem(message)
        list_layout.addWidget(self.msg)

        # 居中发送按钮（主操作 - Primary 配色）
        self.clock.send_func = send_msg
        self.clock.prevent_func = self.wechat.prevent_offline

        send_btn = QPushButton("立即发送")
        send_btn.setMinimumHeight(38)
        send_btn.setProperty("role", "primary")
        send_btn.clicked.connect(send_msg)
        list_layout.addWidget(send_btn)

        # 时间间隔参数：放到列表下方，用一行紧凑排列
        params_row = QHBoxLayout()
        params_row.setSpacing(12)

        send_interval = MyRangeDoubleSpinBox("用户发送间隔(s)")
        send_interval.spin_box_min.setMinimum(0.0)
        send_interval.spin_box_max.setMinimum(0.0)
        send_interval.spin_box_min.setValue(self.config["settings"]["send_interval"][0])
        send_interval.spin_box_max.setValue(self.config["settings"]["send_interval"][1])

        def change_send_interval():
            self.config["settings"]["send_interval"] = send_interval.get_range()
            self.save_config()

        send_interval.spin_box_min.valueChanged.connect(change_send_interval)
        send_interval.spin_box_max.valueChanged.connect(change_send_interval)

        search_wait = MyRangeDoubleSpinBox("联系人检索等待(s)")
        search_wait.spin_box_min.setMinimum(0.0)
        search_wait.spin_box_max.setMinimum(0.0)
        search_wait.spin_box_min.setValue(self.config["settings"]["search_wait"][0])
        search_wait.spin_box_max.setValue(self.config["settings"]["search_wait"][1])

        def change_search_wait():
            range_val = search_wait.get_range()
            self.config["settings"]["search_wait"] = range_val
            self.wechat.search_wait = range_val
            self.save_config()

        search_wait.spin_box_min.valueChanged.connect(change_search_wait)
        search_wait.spin_box_max.valueChanged.connect(change_search_wait)

        params_row.addWidget(send_interval)
        params_row.addWidget(search_wait)
        list_layout.addLayout(params_row)

        hbox.addLayout(list_layout, 1)

        # 右：按钮组
        vbox_right = QVBoxLayout()
        vbox_right.setSpacing(6)
        load_btn = QPushButton("导入内容 TXT")
        load_btn.clicked.connect(load_text)
        text_btn = QPushButton("添加文本")
        text_btn.clicked.connect(add_text)
        file_btn = QPushButton("添加文件")
        file_btn.clicked.connect(add_file)
        del_btn = QPushButton("删除内容")
        del_btn.clicked.connect(del_content)

        vbox_right.addWidget(text_btn)
        vbox_right.addWidget(file_btn)
        vbox_right.addWidget(del_btn)
        vbox_right.addWidget(load_btn)
        vbox_right.addStretch(1)
        hbox.addLayout(vbox_right)

        outer.addLayout(hbox)

        return group

    # 提供选择微信版本的下拉框
    def init_version_choose(self):
        def switch_version(label):
            self.config["settings"]["system_version"] = label
            self._reinit_wechat()
            self.save_config()

        info = QLabel("请选择你的微信版本（如果没有严格匹配，则选择你当前版本附近的版本号）")
        combo = QComboBox()
        combo.addItems(get_version_labels())

        saved = self.config["settings"].get("system_version", get_default_version())
        if saved in VERSIONS:
            combo.setCurrentText(saved)

        combo.currentTextChanged.connect(switch_version)

        vbox = QVBoxLayout()
        vbox.addWidget(info)
        vbox.addWidget(combo)
        return vbox

    # 提供选择微信语言版本的按钮
    def init_language_choose(self):
        def switch_language():
            if lang_zh_CN_btn.isChecked():
                self.wechat.lc = WeChatLocale("zh-CN")
                self.config["settings"]["language"] = "zh-CN"

            elif lang_zh_TW_btn.isChecked():
                self.wechat.lc = WeChatLocale("zh-TW")
                self.config["settings"]["language"] = "zh-TW"

            elif lang_en_btn.isChecked():
                self.wechat.lc = WeChatLocale("en-US")
                self.config["settings"]["language"] = "en-US"

            self.save_config()

        # 提示信息
        info = QLabel("请选择你的微信系统语言")

        # 选择按钮
        lang_zh_CN_btn = QRadioButton("简体中文")
        lang_zh_TW_btn = QRadioButton("繁体中文")
        lang_en_btn = QRadioButton("English")

        if self.config["settings"]["language"] == "zh-CN":
            lang_zh_CN_btn.setChecked(True)

        elif self.config["settings"]["language"] == "zh-TW":
            lang_zh_TW_btn.setChecked(True)

        elif self.config["settings"]["language"] == "en-US":
            lang_en_btn.setChecked(True)

        # 选择按钮的响应事件
        lang_zh_CN_btn.clicked.connect(switch_language)
        lang_zh_TW_btn.clicked.connect(switch_language)
        lang_en_btn.clicked.connect(switch_language)

        # 整体布局
        hbox = QHBoxLayout()
        hbox.addWidget(lang_zh_CN_btn)
        hbox.addWidget(lang_zh_TW_btn)
        hbox.addWidget(lang_en_btn)

        vbox = QVBoxLayout()
        vbox.addWidget(info)
        vbox.addLayout(hbox)

        return vbox
    
    # 顶部全局设置：快捷键 + 版本 + 语言 紧凑一行
    def init_top_settings(self):
        # ── 快捷键 ──
        current_hk = self.config['settings'].get('wechat_hotkey', '{Ctrl}{Alt}w')
        self.hotkey_info_label = QLabel(f"启动快捷键: <b>{current_hk}</b>")

        def open_hotkey_dialog():
            dialog = QDialog(self)
            dialog.setWindowTitle("修改微信启动快捷键")
            dialog.setMinimumWidth(480)

            layout = QVBoxLayout()
            notice_label = QLabel(
                "⚠️ 重要说明：\n\n"
                "程序使用微信内置的快捷键来打开/隐藏微信窗口。\n"
                "请确保下方设置的快捷键与微信中的设置一致。\n\n"
                "微信快捷键查看方式：\n"
                "微信 → 设置 → 快捷键 → 显示/隐藏窗口\n\n"
                "⚠️ 注意事项：\n"
                "• 如果微信已经打开且在前台，再次按快捷键会导致微信窗口被隐藏\n"
                "• 为避免此问题，建议在使用定时发送功能前，先手动关闭或最小化微信窗口"
            )
            notice_label.setWordWrap(True)
            layout.addWidget(notice_label)

            input_layout = QHBoxLayout()
            input_edit = QLineEdit()
            input_edit.setText(current_hk)
            input_edit.setPlaceholderText("例如: {Ctrl}{Alt}w")
            input_layout.addWidget(QLabel("快捷键:"))
            input_layout.addWidget(input_edit)
            layout.addLayout(input_layout)

            button_layout = QHBoxLayout()
            ok_btn = QPushButton("确定")
            cancel_btn = QPushButton("取消")

            def on_ok():
                new = input_edit.text().strip()
                if new:
                    self.config["settings"]["wechat_hotkey"] = new
                    self.wechat.hotkey = new
                    self.save_config()
                    self.hotkey_info_label.setText(f"启动快捷键: <b>{new}</b>")
                dialog.accept()

            ok_btn.clicked.connect(on_ok)
            cancel_btn.clicked.connect(lambda: dialog.reject())
            button_layout.addStretch()
            button_layout.addWidget(ok_btn)
            button_layout.addWidget(cancel_btn)
            layout.addLayout(button_layout)
            dialog.setLayout(layout)
            dialog.exec_()

        change_hk_btn = QPushButton("更改")
        change_hk_btn.clicked.connect(open_hotkey_dialog)

        hk_widget = QWidget()
        hk_layout = QHBoxLayout(hk_widget)
        hk_layout.setContentsMargins(0, 0, 0, 0)
        hk_layout.setSpacing(6)
        hk_layout.addWidget(self.hotkey_info_label)
        hk_layout.addWidget(change_hk_btn)

        # ── 版本 ──
        version_widget = QWidget()
        version_layout = QHBoxLayout(version_widget)
        version_layout.setContentsMargins(0, 0, 0, 0)
        version_layout.setSpacing(6)
        version_layout.addWidget(QLabel("微信版本:"))
        combo = QComboBox()
        combo.addItems(get_version_labels())
        saved_version = self.config["settings"].get("system_version", get_default_version())
        if saved_version in VERSIONS:
            combo.setCurrentText(saved_version)

        def switch_version(label):
            self.config["settings"]["system_version"] = label
            self._reinit_wechat()
            self.save_config()

        combo.currentTextChanged.connect(switch_version)
        version_layout.addWidget(combo)

        # ── 语言 ──
        lang_widget = QWidget()
        lang_layout = QHBoxLayout(lang_widget)
        lang_layout.setContentsMargins(0, 0, 0, 0)
        lang_layout.setSpacing(6)
        lang_layout.addWidget(QLabel("语言:"))
        lang_zh_CN_btn = QRadioButton("简体")
        lang_zh_TW_btn = QRadioButton("繁体")
        lang_en_btn = QRadioButton("English")

        if self.config["settings"]["language"] == "zh-CN":
            lang_zh_CN_btn.setChecked(True)
        elif self.config["settings"]["language"] == "zh-TW":
            lang_zh_TW_btn.setChecked(True)
        elif self.config["settings"]["language"] == "en-US":
            lang_en_btn.setChecked(True)

        def switch_language():
            if lang_zh_CN_btn.isChecked():
                self.wechat.lc = WeChatLocale("zh-CN")
                self.config["settings"]["language"] = "zh-CN"
            elif lang_zh_TW_btn.isChecked():
                self.wechat.lc = WeChatLocale("zh-TW")
                self.config["settings"]["language"] = "zh-TW"
            elif lang_en_btn.isChecked():
                self.wechat.lc = WeChatLocale("en-US")
                self.config["settings"]["language"] = "en-US"
            self.save_config()

        lang_zh_CN_btn.clicked.connect(switch_language)
        lang_zh_TW_btn.clicked.connect(switch_language)
        lang_en_btn.clicked.connect(switch_language)

        lang_layout.addWidget(lang_zh_CN_btn)
        lang_layout.addWidget(lang_zh_TW_btn)
        lang_layout.addWidget(lang_en_btn)

        # 整体：3 列紧凑横排
        group = QGroupBox("全局设置")
        layout = QHBoxLayout(group)
        layout.setSpacing(24)
        layout.setContentsMargins(14, 18, 14, 10)
        layout.addWidget(hk_widget, 1)
        layout.addWidget(version_widget, 1)
        layout.addWidget(lang_widget, 1)
        return group

    def initUI(self):
        # 5 区块 GroupBox 垂直堆叠
        settings_bar = self.init_top_settings()
        contacts_group = self.init_choose_contacts()
        msg_group = self.init_send_msg()
        auto_reply_group = self.init_auto_reply()
        clock_group = self.init_clock()

        # 顶部品牌栏
        brand = QWidget()
        brand.setObjectName("BrandBar")
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(20, 14, 20, 14)
        brand_layout.setSpacing(10)
        title = QLabel("auto-wechat")
        title.setObjectName("BrandTitle")
        subtitle = QLabel("  ·  微信自动化助手")
        subtitle.setObjectName("BrandSubtitle")
        brand_layout.addWidget(title)
        brand_layout.addWidget(subtitle)
        brand_layout.addStretch(1)
        version_tag = QLabel("v2.0")
        version_tag.setObjectName("BrandVersion")
        brand_layout.addWidget(version_tag)

        # 中间容器，可滚动
        center_widget = QWidget()
        center_widget.setObjectName("PageBg")
        center_layout = QVBoxLayout(center_widget)
        center_layout.setSpacing(16)
        center_layout.setContentsMargins(24, 20, 24, 24)
        center_layout.addWidget(settings_bar)
        center_layout.addWidget(contacts_group)
        center_layout.addWidget(msg_group)
        center_layout.addWidget(auto_reply_group)
        center_layout.addWidget(clock_group)
        center_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(center_widget)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setViewportMargins(0, 0, 0, 0)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(brand)
        outer.addWidget(scroll)

        # ─── 全局统一样式表（深色高级感 · Linear 风格） ───
        self.setStyleSheet("""
            /* ─── 字体基础 ─── */
            QWidget {
                font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
                font-size: 19px;
                color: #1f2937;
            }

            /* ─── 页面背景（深灰）─── */
            QWidget#PageBg {
                background: #eef0f4;
            }

            /* ─── 顶部品牌栏 ─── */
            QWidget#BrandBar {
                background: #0f172a;
                border: none;
            }
            QLabel#BrandTitle {
                color: #f8fafc;
                font-size: 22px;
                font-weight: 700;
                letter-spacing: 0.5px;
                background: transparent;
            }
            QLabel#BrandSubtitle {
                color: #94a3b8;
                font-size: 17px;
                font-weight: 400;
                background: transparent;
            }
            QLabel#BrandVersion {
                color: #64748b;
                font-size: 15px;
                background: transparent;
            }

            /* ─── 卡片 GroupBox ─── */
            QGroupBox {
                font-weight: 700;
                font-size: 20px;
                color: #0f172a;
                border: 1px solid #e2e8f0;
                border-radius: 12px;
                margin-top: 22px;
                padding: 26px 20px 18px 20px;
                background: #ffffff;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 16px;
                padding: 5px 14px;
                color: #ffffff;
                background: #0f172a;
                border-radius: 6px;
            }

            /* ─── 按钮：默认 ─── */
            QPushButton {
                min-height: 40px;
                padding: 6px 18px;
                border: 1px solid #cbd5e1;
                border-radius: 8px;
                background: #ffffff;
                color: #334155;
                font-weight: 500;
                font-size: 18px;
            }
            QPushButton:hover {
                background: #f1f5f9;
                border-color: #94a3b8;
            }
            QPushButton:pressed {
                background: #e2e8f0;
            }
            QPushButton:disabled {
                background: #f1f5f9;
                color: #94a3b8;
                border-color: #e2e8f0;
            }

            /* ─── 按钮：Primary ─── */
            QPushButton[role="primary"] {
                background: #4f46e5;
                color: #ffffff;
                border: 1px solid #4338ca;
                font-weight: 700;
                font-size: 20px;
                min-height: 46px;
            }
            QPushButton[role="primary"]:hover { background: #4338ca; }
            QPushButton[role="primary"]:pressed { background: #3730a3; }

            /* ─── 按钮：Success ─── */
            QPushButton[role="success"] {
                background: #059669;
                color: #ffffff;
                border: 1px solid #047857;
                font-weight: 600;
            }
            QPushButton[role="success"]:hover { background: #047857; }
            QPushButton[role="success"]:pressed { background: #065f46; }

            /* ─── 按钮：Warning ─── */
            QPushButton[role="warning"] {
                background: #f59e0b;
                color: #ffffff;
                border: 1px solid #d97706;
                font-weight: 600;
            }
            QPushButton[role="warning"]:hover { background: #d97706; }
            QPushButton[role="warning"]:checked {
                background: #dc2626;
                border-color: #b91c1c;
            }

            /* ─── 按钮：Danger ─── */
            QPushButton[role="danger"] {
                background: #dc2626;
                color: #ffffff;
                border: 1px solid #b91c1c;
                font-weight: 600;
            }
            QPushButton[role="danger"]:hover { background: #b91c1c; }

            /* ─── 输入控件 ─── */
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
                min-height: 38px;
                padding: 5px 12px;
                border: 1.5px solid #cbd5e1;
                border-radius: 8px;
                background: #ffffff;
                selection-background-color: #c7d2fe;
                font-size: 18px;
            }
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
                border-color: #4f46e5;
                background: #fafafe;
            }
            QComboBox::drop-down {
                border: none;
                width: 22px;
            }

            /* ─── 列表 ─── */
            QListWidget {
                border: 1.5px solid #e2e8f0;
                border-radius: 10px;
                background: #f8fafc;
                padding: 4px;
                outline: 0;
                font-size: 18px;
            }
            QListWidget::item {
                border-radius: 6px;
                padding: 8px 12px;
                margin: 3px 4px;
                color: #1e293b;
            }
            QListWidget::item:hover { background: #e0e7ff; }
            QListWidget::item:selected {
                background: #4f46e5;
                color: #ffffff;
            }

            /* ─── 文本域 ─── */
            QTextEdit {
                border: 1.5px solid #e2e8f0;
                border-radius: 10px;
                background: #f8fafc;
                padding: 8px;
                font-size: 18px;
            }
            QTextEdit:focus { border-color: #4f46e5; background: #ffffff; }

            /* ─── 标签 ─── */
            QLabel {
                color: #475569;
                background: transparent;
                font-size: 18px;
            }
            QLabel[role="title"] {
                color: #0f172a;
                font-weight: 700;
                font-size: 20px;
            }
            QLabel[role="hint"] {
                color: #94a3b8;
                font-size: 14px;
            }
            QLabel[role="success"] { color: #059669; font-weight: 700; }
            QLabel[role="danger"]  { color: #dc2626; font-weight: 700; }

            /* ─── 单选 ─── */
            QRadioButton {
                spacing: 8px;
                color: #334155;
                font-size: 18px;
            }
            QRadioButton::indicator {
                width: 18px; height: 18px;
                border-radius: 9px;
                border: 2px solid #cbd5e1;
                background: #ffffff;
            }
            QRadioButton::indicator:hover { border-color: #94a3b8; }
            QRadioButton::indicator:checked {
                border-color: #4f46e5;
                background: #4f46e5;
            }

            /* ─── 复选框 ─── */
            QCheckBox {
                spacing: 8px;
                color: #334155;
                font-size: 18px;
            }
            QCheckBox::indicator {
                width: 18px; height: 18px;
                border-radius: 4px;
                border: 2px solid #cbd5e1;
                background: #ffffff;
            }
            QCheckBox::indicator:checked {
                background: #4f46e5;
                border-color: #4338ca;
            }

            /* ─── 滚动条 ─── */
            QScrollBar:vertical {
                width: 10px;
                background: transparent;
                margin: 6px 3px;
            }
            QScrollBar::handle:vertical {
                background: #cbd5e1;
                border-radius: 5px;
                min-height: 40px;
            }
            QScrollBar::handle:vertical:hover { background: #94a3b8; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)

        self.setWindowTitle('auto-wechat')
        self.resize(900, 980)
        self.show()
        # 防止窗口被其他应用遮挡到看不见（双击 bat 启动时 cwd 可能变化
        # 导致窗口被丢到屏幕外或别的应用下方；强制置顶 + 激活）
        self.raise_()
        self.activateWindow()


if __name__ == '__main__':
    app = QApplication(sys.argv)

    # ── 全局未捕获异常处理（避免静默闪退，并把 traceback 写入日志） ──
    LOG_FILE = "easychat_crash.log"

    def _log_crash(prefix, exc_type, exc_value, exc_tb):
        import traceback
        lines = traceback.format_exception(exc_type, exc_value, exc_tb)
        msg = f"[{prefix}] " + "".join(lines)
        # 写文件
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(msg + "\n" + "-" * 60 + "\n")
        except OSError:
            pass
        # 终端仍然打印（开发期）
        sys.stderr.write(msg)
        # 弹窗告诉用户（限主线程；GUI 未就绪时跳过）
        try:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.critical(
                None,
                "auto-wechat 异常",
                f"发生了未处理的异常，程序可能被中断。\n\n"
                f"详细堆栈已写入：{os.path.abspath(LOG_FILE)}\n\n"
                f"错误类型：{exc_type.__name__}\n错误摘要：{exc_value}",
            )
        except Exception:
            pass

    sys.excepthook = lambda et, ev, tb: _log_crash("uncaught", et, ev, tb)
    # Qt 控件内部异常也走 sys.excepthook（PyQt5 默认行为）

    # ── 主窗口 ──
    ex = WechatGUI()

    # ── 安全网：确保窗口不会跑到屏幕外 ──
    # 上次窗口位置在已断开的多屏上时，会导致「启动后看不到窗口」。
    sg = app.primaryScreen().availableGeometry()
    if not sg.intersects(ex.frameGeometry()):
        ex.move(sg.x() + 100, sg.y() + 100)

    # ── 启动横幅（让 cmd / bat 启动器能看到 GUI 真的起来了） ──
    print("[GUI] auto-wechat 已启动，窗口标题：", ex.windowTitle(), flush=True)
    print("[GUI] 关闭 GUI 窗口或按 Ctrl+C 退出", flush=True)

    sys.exit(app.exec_())