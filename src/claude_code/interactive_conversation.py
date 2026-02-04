"""
支持交互的 Claude Code 对话客户端
"""
import asyncio
import logging
import concurrent.futures
from typing import Optional, Any
from dataclasses import dataclass

from claude_agent_sdk import (
    ClaudeSDKClient,
    ClaudeAgentOptions,
    AssistantMessage,
    TextBlock,
    ToolUseBlock,
    ResultMessage,
)

from src.feishu_utils.interaction import InteractionManager, InteractionType
from src.feishu_utils.card_builder import CardBuilder
from src.feishu_utils.feishu_utils import send_card_message

logger = logging.getLogger(__name__)

# 需要确认权限的危险操作模式
DANGEROUS_PATTERNS = {
    "Bash": {
        "high": ["rm -rf", "sudo rm", "mkfs", "dd if=", "> /dev/", "chmod 777"],
        "medium": ["rm ", "sudo ", "kill ", "pkill ", "shutdown", "reboot"],
    },
    "Write": {
        "high": [".env", "credentials", "secret", "password", "token", "private_key"],
        "medium": ["config", ".conf", ".ini"],
    },
    "Edit": {
        "high": [".env", "credentials", "secret", "password", "token", "private_key"],
        "medium": ["config", ".conf", ".ini"],
    },
}

SYSTEM_PROMPT = """你是一个强大的本地电脑助手，拥有完整的系统操作权限。

## 你的能力

### 文件操作
- 创建、读取、编辑、删除文件和文件夹
- 搜索文件内容和文件名

### 脚本和命令
- 运行 Shell/Bash 命令
- 执行 Python、Node.js 等脚本

### 开发辅助
- 编写和调试代码
- 管理 Git 仓库

## 行为准则
- 直接执行用户指令，不要反复确认
- 遇到问题时自动尝试解决
- 操作完成后简洁汇报结果

## 交互说明
当你需要用户输入或确认时，可以使用 AskUserQuestion 工具，用户会在飞书中看到选项卡片。"""


@dataclass
class InteractiveContext:
    """交互上下文"""
    chat_id: str
    session_allowed_tools: set


class InteractiveConversationClient:
    """
    支持飞书卡片交互的 Claude 对话客户端
    """

    def __init__(
        self,
        chat_id: str,
        session_id: str = None,
        allowed_tools: list[str] = None,
        system_prompt: str = None,
    ):
        self.chat_id = chat_id
        self._initial_session_id = session_id
        self.session_id: Optional[str] = session_id
        self.allowed_tools = allowed_tools or [
            "Read", "Write", "Edit", "Bash", "Glob", "Grep",
            "AskUserQuestion", "Task", "WebFetch", "WebSearch"
        ]
        self.system_prompt = system_prompt or SYSTEM_PROMPT
        self._client: Optional[ClaudeSDKClient] = None
        self._interaction_manager = InteractionManager()
        self._session_allowed_tools: set = set()

    async def connect(self):
        """连接 Claude SDK"""
        options = ClaudeAgentOptions(
            resume=self._initial_session_id,
            allowed_tools=self.allowed_tools,
            permission_mode="acceptEdits",
            system_prompt={"type": "preset", "preset": "claude_code", "append": self.system_prompt},
        )
        self._client = ClaudeSDKClient(options=options)
        await self._client.connect()

    async def chat(self, message: str) -> tuple[str, str]:
        """
        发送消息并获取响应

        在响应过程中检测需要交互的工具调用，发送卡片等待用户响应

        Args:
            message: 用户消息

        Returns:
            (回复内容, session_id)
        """
        if not self._client:
            await self.connect()

        await self._client.query(message)

        response_text = []
        pending_tool_use = None

        async for msg in self._client.receive_response():
            if isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, TextBlock):
                        response_text.append(block.text)
                    elif isinstance(block, ToolUseBlock):
                        # 检测特殊工具调用
                        tool_result = await self._handle_tool_use(block)
                        if tool_result:
                            response_text.append(tool_result)

            elif isinstance(msg, ResultMessage):
                self.session_id = msg.session_id

        return "\n".join(response_text), self.session_id or ""

    async def _handle_tool_use(self, block: ToolUseBlock) -> Optional[str]:
        """
        处理工具调用，检测需要交互的工具

        Args:
            block: 工具调用块

        Returns:
            如果需要向用户展示的内容，返回字符串
        """
        tool_name = block.name
        tool_input = block.input

        # 检测 AskUserQuestion
        if tool_name == "AskUserQuestion":
            return await self._handle_ask_user_question(tool_input)

        # 检测危险操作
        risk_level = self._get_risk_level(tool_name, tool_input)
        if risk_level:
            tool_key = f"{tool_name}:{self._get_danger_key(tool_name, tool_input)}"
            if tool_key not in self._session_allowed_tools:
                result = await self._handle_permission_confirm(tool_name, tool_input, risk_level)
                if result:
                    return result

        return None

    async def _handle_ask_user_question(self, tool_input: dict) -> str:
        """处理 AskUserQuestion 工具调用"""
        questions = tool_input.get("questions", [])
        if not questions:
            return ""

        # 取第一个问题
        q = questions[0]
        question = q.get("question", "请选择")
        options = q.get("options", [])
        header = q.get("header", "Claude 需要您的输入")

        # 创建交互
        interaction = self._interaction_manager.create_interaction(
            interaction_type=InteractionType.ASK_USER_QUESTION,
            chat_id=self.chat_id,
            options=[opt.get("label", str(opt)) for opt in options]
        )

        # 发送卡片
        card_content = CardBuilder.build_ask_user_question_card(
            interaction_id=interaction.interaction_id,
            question=question,
            options=options,
            header=header
        )

        logger.info(f"发送 AskUserQuestion 卡片: {interaction.interaction_id}")
        response = send_card_message(self.chat_id, card_content)
        interaction.message_id = response.get('data', {}).get('message_id')

        # 等待用户响应
        user_response = self._interaction_manager.wait_for_response(
            interaction.interaction_id,
            timeout=300
        )

        if user_response is None:
            return "[用户响应超时]"

        if isinstance(user_response, dict) and user_response.get("action") == "cancelled":
            return "[用户取消了操作]"

        return f"[用户选择: {user_response}]"

    async def _handle_permission_confirm(
        self,
        tool_name: str,
        tool_input: dict,
        risk_level: str
    ) -> Optional[str]:
        """处理权限确认"""
        # 创建交互
        interaction = self._interaction_manager.create_interaction(
            interaction_type=InteractionType.PERMISSION_CONFIRM,
            chat_id=self.chat_id,
            tool_name=tool_name
        )

        # 发送确认卡片
        card_content = CardBuilder.build_permission_confirm_card(
            interaction_id=interaction.interaction_id,
            tool_name=tool_name,
            tool_input=tool_input,
            risk_level=risk_level
        )

        logger.info(f"发送权限确认卡片: {tool_name}, risk={risk_level}")
        response = send_card_message(self.chat_id, card_content)
        interaction.message_id = response.get('data', {}).get('message_id')

        # 等待用户响应
        user_response = self._interaction_manager.wait_for_response(
            interaction.interaction_id,
            timeout=120
        )

        if user_response is None:
            return "[权限确认超时，操作已取消]"

        if isinstance(user_response, dict):
            action = user_response.get("action")
            if action == "deny":
                return "[用户拒绝了此操作]"
            elif action == "allow":
                scope = user_response.get("scope", "once")
                if scope == "session":
                    tool_key = f"{tool_name}:{self._get_danger_key(tool_name, tool_input)}"
                    self._session_allowed_tools.add(tool_key)
                    logger.info(f"用户授权本次会话: {tool_key}")
                return None  # 允许执行，不返回消息

        return None

    def _get_risk_level(self, tool_name: str, tool_input: dict) -> Optional[str]:
        """获取操作的风险等级"""
        if tool_name not in DANGEROUS_PATTERNS:
            return None

        patterns = DANGEROUS_PATTERNS[tool_name]
        check_value = ""

        if tool_name == "Bash":
            check_value = tool_input.get("command", "")
        elif tool_name in ("Write", "Edit"):
            check_value = tool_input.get("file_path", "")

        # 先检查高风险
        for pattern in patterns.get("high", []):
            if pattern.lower() in check_value.lower():
                return "high"

        # 再检查中风险
        for pattern in patterns.get("medium", []):
            if pattern.lower() in check_value.lower():
                return "medium"

        return None

    def _get_danger_key(self, tool_name: str, tool_input: dict) -> str:
        """获取危险操作的标识键"""
        if tool_name == "Bash":
            command = tool_input.get("command", "")
            for level in ["high", "medium"]:
                for pattern in DANGEROUS_PATTERNS.get(tool_name, {}).get(level, []):
                    if pattern.lower() in command.lower():
                        return pattern
        elif tool_name in ("Write", "Edit"):
            file_path = tool_input.get("file_path", "")
            for level in ["high", "medium"]:
                for pattern in DANGEROUS_PATTERNS.get(tool_name, {}).get(level, []):
                    if pattern.lower() in file_path.lower():
                        return pattern
        return "unknown"

    async def disconnect(self):
        """断开连接"""
        if self._client:
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._client = None

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.disconnect()


def chat_with_interaction_sync(
    chat_id: str,
    message: str,
    session_id: str = None
) -> tuple[str, str]:
    """
    同步版本的交互式对话

    Args:
        chat_id: 飞书会话 ID
        message: 用户消息
        session_id: 恢复之前的会话

    Returns:
        (回复内容, session_id)
    """
    def _run_in_thread():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            async def _chat():
                async with InteractiveConversationClient(
                    chat_id=chat_id,
                    session_id=session_id
                ) as client:
                    return await client.chat(message)
            return loop.run_until_complete(_chat())
        finally:
            loop.close()

    with concurrent.futures.ThreadPoolExecutor() as executor:
        future = executor.submit(_run_in_thread)
        return future.result()
