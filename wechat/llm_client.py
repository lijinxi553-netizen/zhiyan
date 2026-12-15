"""
LLM 客户端 — 支持 OpenAI-compatible API（OpenAI / Claude / DeepSeek / 硅基流动 / Ollama 等）。
统一封装：只暴露一个 call(prompt, system_prompt=None, temperature=None, max_tokens=None) -> str。

记忆支持：
- 短期记忆：ChatHistory 多轮对话上下文，通过 append_history / clear_history 管理
  history_max：最多保留多少轮（每轮含 user+assistant 两条消息）
- 长期记忆：UserMemory 用户事实库，通过 load_memory / save_memory / add_fact 管理
  memory_file：JSON 文件路径，持久化到磁盘
"""

import json
import re
import time
import os
import urllib.request
import urllib.error
import shutil
import tempfile
import threading
import logging
from collections import deque


# 商业化部署需要排障通道：把 UserMemory 错误记录到文件 + 终端
_logger = logging.getLogger("easyChat.llm_client")
if not _logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    _logger.addHandler(_h)
    _logger.setLevel(logging.WARNING)


def mask_api_key(api_key: str) -> str:
    """把 API Key 改成安全显示形式：'' -> ''，'abc12345xyz' -> 'ab...xyz (len=11)'。
    用于错误消息 / 状态提示，避免泄露完整 key。
    """
    if not api_key:
        return ""
    k = str(api_key).strip()
    if len(k) <= 6:
        return "***"
    return f"{k[:2]}...{k[-4:]} (len={len(k)})"


def sanitize_error_msg(msg: str, api_key: str = "") -> str:
    """从错误消息里剥离 API Key / Authorization 头等敏感信息。"""
    s = str(msg)
    if api_key:
        k = str(api_key).strip()
        if k:
            s = s.replace(k, mask_api_key(k))
            s = s.replace(f"Bearer {k}", f"Bearer {mask_api_key(k)}")
    # 兜底：去掉任何 Bearer xxx 形式
    import re as _re
    s = _re.sub(r"(Bearer\s+)[A-Za-z0-9_\-\.]{6,}", r"\1***", s)
    return s


# 用于清除 reasoning models（如 deepseek-reasoner）输出的 思考块
# raw string 中直接包含 标签
_THINK_BLOCK_RE = re.compile(r"q.*?bq", re.DOTALL)


class ChatHistory:
    """
    短期对话上下文 — deque 结构，最多保留 N 轮对话。
    每次 ask 会自动把 (user, assistant) 对 push 进去，超出容量自动丢弃最老的一轮。

    实现细节：deque 的 maxlen 是「消息条数」，每轮 2 条消息，所以内部存 max_rounds * 2。
    """

    def __init__(self, max_rounds: int = 10):
        self.max_rounds = max(1, int(max_rounds))
        # deque of (role, content) tuples; role = "user" | "assistant"
        # maxlen = max_rounds * 2（每轮含 user + assistant 各一条）
        self._deque: deque = deque(maxlen=self.max_rounds * 2)

    def append(self, user_msg: str, assistant_msg: str):
        """追加一轮对话。"""
        self._deque.append({"role": "user", "content": user_msg})
        self._deque.append({"role": "assistant", "content": assistant_msg})

    def get_messages(self) -> list[dict]:
        """返回可序列化消息列表（不含 system）供 LLM 调用。"""
        return list(self._deque)

    def clear(self):
        self._deque.clear()

    def __len__(self):
        return len(self._deque) // 2  # rounds, not messages


class UserMemory:
    """
    长期用户记忆库 — 持久化到 JSON 文件，以 key-value 事实列表存储。
    add_fact(key, value)：追加/更新一条事实
    format_for_system()：将所有事实格式化为 <<LONG_TERM_MEMORY>>... 文本段，注入 system prompt

    写入采用原子替换（tempfile + os.replace），避免写入中途崩溃导致文件损坏。
    """

    DEFAULT_SYSTEM_TEMPLATE = (
        "你是一个友善的微信助手，收到用户消息后给出一个简短、友好的自动回复。\n"
        "以下是与该用户相关的已知信息，回复时可参考：\n"
        "<<LONG_TERM_MEMORY>>\n"
        "{facts}"
        "<</LONG_TERM_MEMORY>>"
    )

    def __init__(self, memory_file: str, system_template: str = ""):
        self.memory_file = memory_file
        self.system_template = system_template or self.DEFAULT_SYSTEM_TEMPLATE
        self._facts: dict[str, str] = {}  # key -> value
        # 写文件用锁，防止多线程同时写损坏 JSON
        self._write_lock = threading.Lock()
        self._loaded = False
        self.load()

    # ── 持久化 ────────────────────────────────────────────

    def load(self):
        """从磁盘加载事实。文件不存在 / 解析失败都安全降级为空。"""
        self._facts = {}
        if not os.path.exists(self.memory_file):
            self._loaded = True
            return
        try:
            with open(self.memory_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._facts = {str(k): str(v) for k, v in data.items()}
            else:
                # 顶层是 list / 其它结构，按空处理
                self._facts = {}
        except (json.JSONDecodeError, IOError, OSError) as e:
            # 损坏文件备份到 .bak，不让用户数据无声丢失
            try:
                bak = self.memory_file + f".corrupt-{int(time.time())}.bak"
                shutil.copy2(self.memory_file, bak)
                _logger.warning("记忆文件损坏，已备份到 %s: %s", bak, e)
            except OSError as ee:
                _logger.error("备份损坏文件失败: %s", ee)
            self._facts = {}
        finally:
            self._loaded = True

    def save(self):
        """原子写入：写到同目录临时文件，再 os.replace 覆盖。"""
        with self._write_lock:
            target_dir = os.path.dirname(self.memory_file) or "."
            try:
                os.makedirs(target_dir, exist_ok=True)
            except OSError as e:
                _logger.error("无法创建记忆目录 %s: %s", target_dir, e)
                return
            fd, tmp_path = tempfile.mkstemp(
                prefix=".llm_memory_", suffix=".tmp", dir=target_dir
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self._facts, f, ensure_ascii=False, indent=2)
                os.replace(tmp_path, self.memory_file)
            except (OSError, IOError) as e:
                _logger.error("写入记忆文件失败: %s", e)
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    # ── 操作 ─────────────────────────────────────────────

    def add_fact(self, key: str, value: str):
        """追加/覆盖一条事实，保存到磁盘。空 key/value 会被丢弃。"""
        key = str(key).strip()
        value = str(value).strip()
        if not key or not value:
            return
        self._facts[key] = value
        self.save()

    def remove_fact(self, key: str):
        if key in self._facts:
            del self._facts[key]
            self.save()

    def clear(self):
        self._facts.clear()
        self.save()

    def get_fact_count(self) -> int:
        """返回已记忆的事实条数（公开 API，避免外部访问私有字段）。"""
        return len(self._facts)

    def get_facts_snapshot(self) -> dict:
        """返回事实字典的浅拷贝（外部遍历时安全）。"""
        return dict(self._facts)

    # ── 格式化 ───────────────────────────────────────────

    def format_for_system(self) -> str:
        """生成注入 system prompt 的记忆文本段。"""
        if not self._facts:
            return "（暂无已知信息）"
        lines = [f"[{k}] {v}" for k, v in self._facts.items()]
        return "\n".join(lines)

    def format_for_llm_extract(self) -> str:
        """生成引导模型提取新事实的提示文本段（插入 user message 末尾）。"""
        if not self._facts:
            return ""
        return (
            "\n\n--- 已知的用户信息 ---\n" + self.format_for_system() +
            "\n--- 请根据本次对话，如有新的用户信息需要记忆，用以下格式返回：\n"
            "【记忆】key=要记忆的主题, value=具体内容\n"
            "如果本次对话没有新信息，请忽略，不要输出任何【记忆】标记。"
        )

    def get_facts(self) -> dict:
        """公开 API：返回事实字典的快照（外部安全遍历用）。"""
        return dict(self._facts)


class LLMClient:
    """调用 OpenAI-compatible 接口，失败时抛出异常（由调用方处理重试/日志）。

    可选绑定 ChatHistory（短期）和 UserMemory（长期），调用 call_with_memory()
    时自动注入上下文并在回复后提取新事实持久化。
    """

    # 提取记忆的正则：从模型回复中捞出 【记忆】key=value 格式
    _MEMORY_RE = re.compile(r"【记忆】\s*key\s*=\s*(.+?)\s*[,，]\s*value\s*=\s*(.+?)\s*(?:\n|$)", re.IGNORECASE)

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout: int = 60,
        history: ChatHistory | None = None,
        user_memory: UserMemory | None = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.history = history          # 短期记忆
        self.user_memory = user_memory  # 长期记忆

    # ------------------------------------------------------------------ public

    def call(
        self,
        prompt: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: int = 512,
    ) -> str:
        """发一次对话请求，返回模型生成的文本。
        网络错误 / API 报错 / 解析失败均抛出异常。
        """
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        messages = self._build_messages(prompt, system_prompt)

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        req.add_header("Content-Type", "application/json; charset=utf-8")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body_exc = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP {e.code}: {body_exc[:300]}")

        return self._extract_content(data)

    def call_with_memory(
        self,
        prompt: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: int = 512,
    ) -> str:
        """
        带记忆的对话请求：
        1. 把短期历史（ChatHistory）拼入 messages
        2. 在 user prompt 末尾附加长期记忆（UserMemory）提示，引导模型提取新事实
        3. 从回复中解析 【记忆】 标记，写入长期记忆文件
        4. 将本轮对话追加到短期历史
        5. 返回纯回复文本（不含记忆标记）
        """
        messages = self._build_messages(prompt, system_prompt)

        # 长期记忆提示（如果有的话）
        memory_hint = ""
        if self.user_memory:
            memory_hint = self.user_memory.format_for_llm_extract()

        # 在最后一条 user message 后面追加记忆提示
        if memory_hint:
            messages[-1]["content"] += memory_hint

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        req.add_header("Content-Type", "application/json; charset=utf-8")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body_exc = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM HTTP {e.code}: {body_exc[:300]}")

        raw_reply = self._extract_content(data)

        # 从回复中解析并持久化新记忆
        if self.user_memory:
            self._persist_new_facts(raw_reply)

        # 追加到短期历史
        if self.history:
            self.history.append(prompt, raw_reply)

        return raw_reply

    def call_with_retry(
        self,
        prompt: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: int = 512,
        max_retries: int = 2,
        retry_delay: float = 3.0,
    ) -> str:
        """带重试的 call（不走记忆路径，保持原有行为）。"""
        last_err = None
        for attempt in range(max_retries + 1):
            try:
                return self.call(prompt, system_prompt, temperature, max_tokens)
            except Exception as ex:
                last_err = ex
                if attempt < max_retries:
                    time.sleep(retry_delay)
        raise last_err

    # ------------------------------------------------------------------ private

    def _build_messages(self, prompt: str, system_prompt: str) -> list[dict]:
        """构建 messages 列表，短期历史 + system + user(prompt)。"""
        messages = []
        if self.history:
            messages.extend(self.history.get_messages())
        facts = self.user_memory.get_facts() if self.user_memory else {}
        if system_prompt:
            # 长期记忆注入 system prompt
            effective_system = self._inject_long_term_memory(system_prompt)
            messages.insert(0, {"role": "system", "content": effective_system})
        elif self.user_memory and facts:
            # 没有 system_prompt 但有长期记忆，插入一条占位 system
            messages.insert(0, {
                "role": "system",
                "content": self._inject_long_term_memory("你是一个友善的微信助手。")
            })
        messages.append({"role": "user", "content": prompt})
        return messages

    def _inject_long_term_memory(self, base_system: str) -> str:
        """把长期记忆 facts 嵌入 system prompt 的 <<LONG_TERM_MEMORY>> 块。"""
        if not self.user_memory:
            return base_system
        facts = self.user_memory.get_facts()
        if not facts:
            return base_system
        # 如果 base_system 里已经有 <<LONG_TERM_MEMORY>>，替换它
        if "<<LONG_TERM_MEMORY>>" in base_system:
            marker = "<<LONG_TERM_MEMORY>>"
            end = base_system.find("<</LONG_TERM_MEMORY>>")
            if end == -1:
                return base_system
            return (base_system[:base_system.index(marker) + len(marker)]
                    + "\n" + self.user_memory.format_for_system() + "\n"
                    + base_system[end:])
        # 否则追加在末尾
        return base_system.rstrip() + "\n\n以下是与该用户相关的已知信息，回复时可参考：\n<<LONG_TERM_MEMORY>>\n" + self.user_memory.format_for_system() + "\n<</LONG_TERM_MEMORY>>"

    def _persist_new_facts(self, reply: str):
        """从 reply 中解析 【记忆】 标记，写入 UserMemory。"""
        if not self.user_memory:
            return
        for m in self._MEMORY_RE.finditer(reply):
            key, value = m.group(1).strip(), m.group(2).strip()
            if key and value:
                self.user_memory.add_fact(key, value)

    def _extract_content(self, data: dict) -> str:
        """从 OpenAI-compatible 响应体里提取 content，并清洗 thinking 块。"""
        try:
            choices = data["choices"]
            if not choices:
                raise ValueError("响应 choices 为空")
            content = choices[0]["message"]["content"] or ""
            content = content.strip()
            content = _THINK_BLOCK_RE.sub("", content)
            return content.strip()
        except (KeyError, IndexError, TypeError) as e:
            raise ValueError(f"无法解析 LLM 响应体: {e} — {json.dumps(data, ensure_ascii=False)[:200]}")
