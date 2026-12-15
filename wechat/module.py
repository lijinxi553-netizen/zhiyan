import sys
import re
import time
import datetime
import logging
from llm_client import LLMClient, ChatHistory, UserMemory
import threading
import keyboard

from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *


_logger = logging.getLogger("easyChat.module")
if not _logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    _logger.addHandler(_h)
    _logger.setLevel(logging.WARNING)


# 定时发送子线程类
class ClockThread(QThread):
    # 定义信号：用于通知GUI显示错误信息
    error_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        # 是否正在定时
        self.time_counting = False
        # 发送信息的函数
        self.send_func = None
        # 定时列表
        self.clocks = None
        # 是否防止自动下线
        self.prevent_offline = False
        self.prevent_func = None
        # 每隔多少分钟进行一次防止自动下线操作
        self.prevent_count = 60

        # 新增：用于存储已执行过的任务标识，防止重复执行
        self.executed_tasks = set()

        # 用于防止掉线的内部计时器
        self._prevent_timer = 0

    def __del__(self):
        self.wait()

    def run(self):
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            # 初始化防止掉线的计时器，设置为 prevent_count 分钟对应的秒数
            self._prevent_timer = self.prevent_count * 60

            while self.time_counting:
                now = datetime.datetime.now()
                next_event_time = None

                # --- 1. 遍历列表，查找最近的下一个闹钟时间 ---
                try:
                    for i in range(self.clocks.count()):
                        task_id = self.clocks.item(i).text()
                        # 如果任务已经执行过，则跳过
                        if task_id in self.executed_tasks:
                            continue

                        parts = task_id.split(" ")
                        clock_str = " ".join(parts[:5])
                        dt_obj = datetime.datetime.strptime(clock_str, "%Y %m %d %H %M")

                        # 只关心未来的任务
                        if dt_obj > now:
                            # 如果是第一个找到的未来任务，或者比已知的下一个任务更早
                            if next_event_time is None or dt_obj < next_event_time:
                                next_event_time = dt_obj
                except Exception as e:
                    # 在UI更新列表时，直接读取可能会有瞬时错误，做个保护
                    error_msg = f"读取闹钟列表时出错: {e}"
                    _logger.warning(error_msg)
                    # 停止定时任务
                    self.time_counting = False
                    # 发送信号通知GUI显示错误
                    self.error_signal.emit(error_msg)
                    return

                # --- 2. 计算休眠时间 ---
                # 没有任何未来任务时，休眠60秒后再检查，避免忙循环占用CPU
                sleep_seconds = 60

                if next_event_time:
                    delta = (next_event_time - now).total_seconds()
                    # 确保休眠时间不为负
                    sleep_seconds = max(0, delta)

                _logger.debug("下次休眠 %.1fs", sleep_seconds)

                # --- 3. 整合“防止掉线”的逻辑 ---
                if self.prevent_offline:
                    # 取“下一个闹钟”和“下一次防掉线”中更早发生的一个
                    sleep_seconds = min(sleep_seconds, self._prevent_timer)

                # --- 4. 执行休眠 ---
                # sleep_seconds 可能是小数，time.sleep支持
                time.sleep(sleep_seconds)

                # 更新防止掉线的内部计时器
                self._prevent_timer -= sleep_seconds
                if self._prevent_timer <= 0:
                    self._prevent_timer = 0  # 避免变为很大的负数

                # --- 5. 休眠结束，检查并执行到期的任务 ---
                now = datetime.datetime.now()  # 获取唤醒后的精确时间

                # 检查并执行到期的闹钟
                try:
                    for i in range(self.clocks.count()):
                        task_id = self.clocks.item(i).text()
                        if task_id in self.executed_tasks:
                            continue

                        parts = task_id.split(" ")
                        st_ed = parts[5]
                        st, ed = st_ed.split('-')
                        clock_str = " ".join(parts[:5])
                        dt_obj = datetime.datetime.strptime(clock_str, "%Y %m %d %H %M")

                        # 只执行刚刚到期的任务（时间窗口：60秒内）
                        time_diff = (now - dt_obj).total_seconds()
                        if 0 <= time_diff <= 60:
                            if self.send_func:
                                self.send_func(st=int(st), ed=int(ed))
                            # 记录为已执行
                            self.executed_tasks.add(task_id)
                        elif time_diff > 60:
                            # 超过60秒的任务标记为已过期，不再执行
                            self.executed_tasks.add(task_id)

                except Exception as e:
                    error_msg = f"执行任务时读取闹钟列表出错: {e}"
                    _logger.warning(error_msg)
                    # 停止定时任务
                    self.time_counting = False
                    # 发送信号通知GUI显示错误
                    self.error_signal.emit(error_msg)
                    return

                # 检查并执行防止掉线
                if self.prevent_offline and self._prevent_timer <= 0:
                    try:
                        if self.prevent_func:
                            self.prevent_func()
                    except Exception as e:
                        _logger.warning("防止掉线操作失败: %s", e)
                        self.error_signal.emit(f"防止掉线操作失败: {e}")
                    # 重置计时器（无论成功与否都重置，避免连续触发）
                    self._prevent_timer = self.prevent_count * 60


class MyListWidget(QListWidget):
    """支持双击可编辑的QListWidget"""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)  # 设置选择多个

        # 双击可编辑
        self.edited_item = self.currentItem()
        self.close_flag = True
        self.doubleClicked.connect(self.item_double_clicked)
        self.currentItemChanged.connect(self.close_edit)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        """回车事件，关闭edit"""
        super().keyPressEvent(e)
        if e.key() == Qt.Key_Return:
            if self.close_flag:
                self.close_edit()
            self.close_flag = True

    def edit_new_item(self) -> None:
        """edit一个新的item"""
        self.close_flag = False
        self.close_edit()
        count = self.count()
        self.addItem('')
        item = self.item(count)
        self.edited_item = item
        self.openPersistentEditor(item)
        self.editItem(item)

    def item_double_clicked(self, modelindex: QModelIndex) -> None:
        """双击事件"""
        self.close_edit()
        item = self.item(modelindex.row())
        self.edited_item = item
        self.openPersistentEditor(item)
        self.editItem(item)

    def close_edit(self, *_) -> None:
        """关闭edit"""
        if self.edited_item and self.isPersistentEditorOpen(self.edited_item):
            self.closePersistentEditor(self.edited_item)


class MultiInputDialog(QDialog):
    """
    用于用户输入的输入框，可以根据传入的参数自动创建输入框
    """
    def __init__(self, inputs: list, default_values: list = None, parent=None) -> None:
        """
        inputs: list, 代表需要input的标签，如['姓名', '年龄']
        default_values: list, 代表默认值，如['张三', '18']
        """
        super().__init__(parent)
        
        layout = QVBoxLayout(self)
        self.inputs = []
        for n, i in enumerate(inputs):
            layout.addWidget(QLabel(i))
            input = QLineEdit(self)

            # 设置默认值
            if default_values is not None:
                input.setText(default_values[n])

            layout.addWidget(input)
            self.inputs.append(input)
            
        ok_button = QPushButton("确认")
        ok_button.clicked.connect(self.accept)
        
        cancel_button = QPushButton("取消")
        cancel_button.clicked.connect(self.reject)
        
        button_layout = QHBoxLayout()
        button_layout.addWidget(ok_button)
        button_layout.addWidget(cancel_button)
        layout.addLayout(button_layout)
    
    def get_input(self):
        """获取用户输入"""
        return [i.text() for i in self.inputs]


class FileDialog(QDialog):
    """
    文件选择框
    """
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.inputs = []
        layout = QVBoxLayout(self)
        
        layout.addWidget(QLabel("请指定发送给哪些用户(1,2,3代表发送给前三位用户)，如需全部发送请忽略此项"))
        input = QLineEdit(self)
        layout.addWidget(input)
        self.inputs.append(input)
        
        # 选择文件
        choose_layout = QHBoxLayout()

        path = QLineEdit(self)
        choose_layout.addWidget(path)
        self.inputs.append(path)

        file_button = QPushButton("选择文件")
        file_button.clicked.connect(self.select)
        choose_layout.addWidget(file_button)

        layout.addLayout(choose_layout)
        
        # 确认按钮
        ok_button = QPushButton("确认")
        ok_button.clicked.connect(self.accept)

        # 取消按钮
        cancel_button = QPushButton("取消")
        cancel_button.clicked.connect(self.reject)

        # 按钮布局
        button_layout = QHBoxLayout()
        button_layout.addWidget(ok_button)
        button_layout.addWidget(cancel_button)
        layout.addLayout(button_layout)
    
    def select(self):
        path_input = self.inputs[1]
        # 修改为支持多文件选择
        paths = QFileDialog.getOpenFileNames(self, '打开文件', '/home')[0]
        if paths:
            # 将多个文件路径用分号连接显示
            path_input.setText(";".join(paths))
    
    def get_input(self):
        """获取用户输入"""
        return [i.text() for i in self.inputs]


class MyDoubleSpinBox(QWidget):
    def __init__(self, desc: str, **kwargs):
        """
        附带标签的DoubleSpinBox，支持小数输入
        Args:
            desc: 默认的标签
        """
        super().__init__(**kwargs)

        layout = QHBoxLayout()

        self.desc = desc
        self.label = QLabel(desc)

        self.spin_box = QDoubleSpinBox()
        self.spin_box.setDecimals(1)
        self.spin_box.setSingleStep(0.1)
        self.spin_box.setRange(0.0, 60.0)

        layout.addWidget(self.label)
        layout.addWidget(self.spin_box)
        self.setLayout(layout)


class MyRangeDoubleSpinBox(QWidget):
    def __init__(self, desc: str, min_val: float = 0.0, max_val: float = 60.0, step: float = 0.1, **kwargs):
        """
        附带标签的范围DoubleSpinBox，支持小数输入，显示Min-Max两个选择框
        Args:
            desc: 标签描述
            min_val: 范围最小值
            max_val: 范围最大值
            step: 步进值
        """
        super().__init__(**kwargs)

        layout = QHBoxLayout()

        self.label = QLabel(desc)

        self.spin_box_min = QDoubleSpinBox()
        self.spin_box_min.setDecimals(1)
        self.spin_box_min.setSingleStep(step)
        self.spin_box_min.setRange(min_val, max_val)

        self.spin_box_max = QDoubleSpinBox()
        self.spin_box_max.setDecimals(1)
        self.spin_box_max.setSingleStep(step)
        self.spin_box_max.setRange(min_val, max_val)

        layout.addWidget(self.label)
        layout.addWidget(self.spin_box_min)
        layout.addWidget(QLabel("-"))
        layout.addWidget(self.spin_box_max)
        self.setLayout(layout)

    def get_range(self):
        """返回 [min, max] 范围"""
        return [self.spin_box_min.value(), self.spin_box_max.value()]


class MySpinBox(QWidget):
    def __init__(self, desc: str, **kwargs):
        """
        附带标签的SpinBox
        Args:
            desc: 默认的标签
        """
        super().__init__(**kwargs)

        layout = QHBoxLayout()

        # 初始化标签
        self.desc = desc
        self.label = QLabel(desc)
        # self.label.setAlignment(Qt.AlignCenter)

        # 初始化计数器
        self.spin_box = QSpinBox()
        # self.spin_box.valueChanged.connect(self.valuechange)

        layout.addWidget(self.label)
        layout.addWidget(self.spin_box)
        self.setLayout(layout)

    # def valuechange(self):
    #     self.label.setText(f"{self.desc}: {self.spin_box.value()}")


# 自动回复子线程类
class AutoReplyThread(QThread):
    """
    监听聊天列表的轮询线程。命中规则时调用 wechat.send_auto_reply()。
    与 ClockThread 同样拥有 error_signal 将异常抛回 GUI。
    """

    # 用于通知 GUI 显示错误信息
    error_signal = pyqtSignal(str)
    # 用于通知 GUI 更新一条"已回复"的事件状态
    status_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        # 总开关
        self.enabled = False
        # 轮询周期（秒）
        self.poll_interval = 2.0
        # 同一联系人两次回复之间的最小间隔（秒），用于去抖
        self.cooldown_seconds = 60.0
        # wechat 引擎引用（由 GUI 注入）
        self.wechat = None
        # 规则列表引用（GUI 端 QListWidget）
        self.rules_view = None
        # 用于存放"上次回复时间戳"，key=联系人名，value=datetime
        self._last_reply = {}
        # 中断标志（由 GUI 端 Ctrl+Alt+Q 翻转）
        self.should_stop = False

        # LLM 智能回复配置（由 GUI 注入），结构：
        # { "enabled": bool, "api_key": str, "base_url": str, "model": str,
        #   "system_prompt": str, "temperature": float, "max_tokens": int,
        #   "short_memory_rounds": int, "memory_enabled": bool }
        self.llm_config = None

        # 记忆模块（由 GUI 注入；复用同一个 LLMClient 实例以保持 history 状态）
        self._llm_client: LLMClient | None = None
        self._memory_file = "llm_memory.json"

        # llm_config 写入用锁（主线程改 + 工作线程读并发安全）
        self._llm_config_lock = threading.RLock()

        # 基线状态（启动时把当前所有会话 last_msg 缓存为"已知"，
        # 这样启动前已经存在的历史消息不会被误判为"新消息"）
        self._last_seen = {}
        self._baseline_ready = False

    def __del__(self):
        self.wait()

    def set_memory_file(self, path: str):
        """由 GUI 注入记忆文件路径（必须在启动线程之前调用）。"""
        self._memory_file = path

    def update_llm_config(self, cfg: dict):
        """线程安全地替换 LLM 配置。主线程调用，工作线程读取。"""
        if cfg is None:
            return
        with self._llm_config_lock:
            self.llm_config = dict(cfg)  # 浅拷贝，避免外部修改污染线程视图

    def run(self):
        import datetime
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            while self.enabled and not self.should_stop:
                try:
                    if self.wechat is None:
                        self.error_signal.emit("自动回复：未注入 wechat 引擎")
                        return

                    new_msgs = self.wechat.find_new_messages()

                    rules = []
                    if self.rules_view is not None:
                        for i in range(self.rules_view.count()):
                            txt = self.rules_view.item(i).text()
                            parsed = AutoReplyThread._parse_rule(txt)
                            if parsed:
                                rules.append(parsed)

                    # 第一轮扫描: 缓存当前所有 last_msg 为"已知基线"，不回复
                    if not self._baseline_ready:
                        for contact_name, last_msg in new_msgs:
                            self._last_seen[contact_name] = last_msg
                        self._baseline_ready = True
                        self.status_signal.emit(
                            f"基线已建立: {len(self._last_seen)} 条会话, 规则 {len(rules)} 条"
                        )
                        time.sleep(self.poll_interval)
                        continue

                    self.status_signal.emit(
                        f"扫描 {len(new_msgs)} 条会话, 规则 {len(rules)} 条: "
                        f"[{', '.join(n for n, _ in new_msgs[:5])}]"
                    )

                    last_reply_now = datetime.datetime.now()
                    for contact_name, last_msg in new_msgs:
                        if self.should_stop or not self.enabled:
                            break

                        # 消息内容没变 -> 跳过
                        prev = self._last_seen.get(contact_name)
                        if prev is not None and prev == last_msg:
                            continue

                        # 冷却期去抖
                        last = self._last_reply.get(contact_name)
                        if last is not None:
                            delta = (last_reply_now - last).total_seconds()
                            if delta < self.cooldown_seconds:
                                self._last_seen[contact_name] = last_msg
                                continue

                        # 命中规则
                        matched = False
                        for rule in rules:
                            rule_contact, rule_reply, rule_prompt = rule
                            if rule_contact == contact_name:
                                try:
                                    # LLM 智能回复: 当回复内容为 "llm" 时触发
                                    with self._llm_config_lock:
                                        llm_cfg_snapshot = self.llm_config
                                    if (llm_cfg_snapshot
                                            and llm_cfg_snapshot.get("enabled")
                                            and rule_reply.strip().lower() == "llm"):
                                        question = self._strip_timestamp(last_msg)
                                        reply_text = self._call_llm(
                                            question,
                                            contact_name,
                                            rule_prompt=rule_prompt,
                                        )
                                    else:
                                        reply_text = rule_reply

                                    self.wechat.send_auto_reply(contact_name, reply_text)
                                    self._last_reply[contact_name] = datetime.datetime.now()
                                    self._last_seen[contact_name] = reply_text
                                    display = reply_text[:40] + ("..." if len(reply_text) > 40 else "")
                                    self.status_signal.emit(
                                        f"自动回复 {contact_name}: {display}"
                                    )
                                    matched = True
                                except Exception as e:
                                    self.error_signal.emit(
                                        f"自动回复 {contact_name} 失败: {e}"
                                    )
                                break

                        if not matched:
                            self._last_seen[contact_name] = last_msg

                except Exception as e:
                    self.error_signal.emit(f"自动回复线程异常: {e}")
                    pass

                slept = 0.0
                step = 0.5
                while slept < self.poll_interval:
                    if self.should_stop or not self.enabled:
                        return
                    time.sleep(step)
                    slept += step

    @staticmethod
    def _parse_rule(text: str):
        """
        规则字符串格式:
          新格式: "{rank}:{contact}:{tag}:{reply}:{prompt}"
          旧格式（兼容）: "{rank}:{contact}:{tag}:{reply}"
        返回 (contact, reply, prompt)，prompt 可为空。
        """
        try:
            parts = text.split(":", 4)
            if len(parts) < 4:
                return None
            rank = parts[0]
            contact = parts[1].strip()
            tag = parts[2].strip()
            reply = parts[3].strip()
            prompt = parts[4].strip() if len(parts) >= 5 else ""
            if not contact or not reply:
                return None
            return contact, reply, prompt
        except Exception:
            return None
    def _strip_timestamp(self, text: str) -> str:
        """去掉 last_msg 末尾的时间戳后缀（如 "你好  10:30" -> "你好"）。"""
        if not text:
            return ""
        cleaned = re.sub(r"\s+\d{4}[/:]\d{1,2}[/:]?\d{0,2}\s+\d{1,2}:\d{2}(?::\d{2})?$", "", text)
        cleaned = re.sub(r"\s+\d{1,2}:\d{2}(?::\d{2})?$", "", cleaned)
        return cleaned.strip()

    def _call_llm(
        self,
        question: str,
        contact_name: str = "",
        rule_prompt: str = "",
    ) -> str:
        """调用 LLM 生成回复。失败时抛出异常，由调用方处理日志。

        rule_prompt: 单条规则的自定义 prompt。若非空，覆盖全局系统提示词。
        记忆开启时走 call_with_memory()（含多轮上下文+长期记忆提取），
        关闭时走 call_with_retry()（无状态，每次独立调用）。

        设计要点：记忆开关变化时不销毁 LLMClient，避免误触丢失历史/事实。
        history 与 user_memory 在 client 生命周期内常驻，只在调用路径上切换。
        """
        with self._llm_config_lock:
            cfg = self.llm_config
        if not cfg:
            raise ValueError("LLM 未配置")

        memory_enabled = cfg.get("memory_enabled", False)
        short_rounds = max(1, int(cfg.get("short_memory_rounds", 10)))
        # 注意：cfg 已在外层 update_llm_config 时做了浅拷贝；这里再读安全

        # 懒创建 / 重建 LLMClient（仅在端点配置变化时重建，记忆开关不重建）
        if (self._llm_client is None
                or self._llm_client.api_key != cfg.get("api_key", "")
                or self._llm_client.base_url != cfg.get("base_url", "https://api.openai.com/v1")
                or self._llm_client.model != cfg.get("model", "gpt-4o-mini")):
            # 第一次或端点变更：补建/重建 history 与 user_memory
            history = ChatHistory(max_rounds=short_rounds)
            user_mem = UserMemory(self._memory_file)
            self._llm_client = LLMClient(
                api_key=cfg.get("api_key", ""),
                base_url=cfg.get("base_url", "https://api.openai.com/v1"),
                model=cfg.get("model", "gpt-4o-mini"),
                history=history,
                user_memory=user_mem,
            )
        else:
            # 同步轮数（开关变化时不销毁，仅调整容量）
            if self._llm_client.history and self._llm_client.history.max_rounds != short_rounds:
                old = self._llm_client.history
                new = ChatHistory(max_rounds=short_rounds)
                # 把尽可能多的最近消息搬过去
                msgs = old.get_messages()
                # 重新两两配对成 N 轮
                pairs = []
                for i in range(0, len(msgs) - 1, 2):
                    pairs.append((msgs[i]["content"], msgs[i + 1]["content"]))
                for u, a in pairs[-(short_rounds):]:
                    new.append(u, a)
                self._llm_client.history = new

        default_system = cfg.get(
            "system_prompt",
            "你是一个友善的微信助手，收到用户消息后给出一个简短、友好的自动回复。"
        )
        system_prompt = rule_prompt if rule_prompt else default_system

        prompt = (f"[联系人: {contact_name}] {question}"
                  if contact_name else question)

        if rule_prompt:
            self.status_signal.emit("正在调用 LLM (使用规则自定义 prompt)...")
        else:
            self.status_signal.emit("正在调用 LLM...")

        if memory_enabled:
            reply = self._llm_client.call_with_memory(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=float(cfg.get("temperature", 0.7)),
                max_tokens=int(cfg.get("max_tokens", 512)),
            )
        else:
            # 记忆关闭时不走记忆路径，但 history/user_memory 仍然保留，
            # 用户再次开启时可无缝衔接
            reply = self._llm_client.call_with_retry(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=float(cfg.get("temperature", 0.7)),
                max_tokens=int(cfg.get("max_tokens", 512)),
                max_retries=2,
                retry_delay=3.0,
            )

        if not reply:
            raise ValueError("LLM 返回空内容")
        return reply

    # ── 记忆管理（供 GUI 调用） ───────────────────────────

    def clear_short_memory(self):
        """清空短期对话历史（当前进程内的多轮上下文）。"""
        if self._llm_client and self._llm_client.history:
            self._llm_client.history.clear()

    def clear_long_memory(self):
        """清空长期记忆库（llm_memory.json 全部删除）。"""
        if self._llm_client and self._llm_client.user_memory:
            self._llm_client.user_memory.clear()

    def clear_all_memory(self):
        """同时清空短期和长期记忆。"""
        self.clear_short_memory()
        self.clear_long_memory()

    def get_memory_stats(self) -> dict:
        """返回记忆统计：短期轮数 + 长期事实条数。"""
        short_rounds = 0
        long_count = 0
        if self._llm_client:
            if self._llm_client.history:
                short_rounds = len(self._llm_client.history)
            if self._llm_client.user_memory:
                long_count = self._llm_client.user_memory.get_fact_count()
        return {"short_rounds": short_rounds, "long_facts": long_count}

