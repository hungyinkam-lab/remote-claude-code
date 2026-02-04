"""
交互管理器 - 管理飞书卡片交互状态
"""
import time
import threading
from dataclasses import dataclass, field
from typing import Optional, Any
from enum import Enum


class InteractionType(Enum):
    ASK_USER_QUESTION = "ask_user_question"
    PERMISSION_CONFIRM = "permission_confirm"
    PLAN_APPROVAL = "plan_approval"


@dataclass
class PendingInteraction:
    """等待中的交互"""
    interaction_id: str
    interaction_type: InteractionType
    chat_id: str
    message_id: Optional[str] = None
    event: threading.Event = field(default_factory=threading.Event)
    result: Optional[Any] = None
    options: list[str] = field(default_factory=list)
    tool_name: Optional[str] = None
    plan_content: Optional[str] = None


class InteractionManager:
    """
    交互管理器 - 单例模式

    管理待处理的卡片交互，支持同步等待用户响应
    """
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._pending: dict[str, PendingInteraction] = {}
                    cls._instance._pending_lock = threading.Lock()
        return cls._instance

    def create_interaction(
        self,
        interaction_type: InteractionType,
        chat_id: str,
        **kwargs
    ) -> PendingInteraction:
        """
        创建新的待处理交互

        Args:
            interaction_type: 交互类型
            chat_id: 飞书会话 ID
            **kwargs: 额外参数 (options, tool_name, plan_content 等)

        Returns:
            PendingInteraction 对象
        """
        interaction_id = f"{chat_id}_{int(time.time() * 1000)}"
        interaction = PendingInteraction(
            interaction_id=interaction_id,
            interaction_type=interaction_type,
            chat_id=chat_id,
            **kwargs
        )
        with self._pending_lock:
            self._pending[interaction_id] = interaction
        return interaction

    def wait_for_response(self, interaction_id: str, timeout: float = 300) -> Optional[Any]:
        """
        等待用户响应（阻塞）

        Args:
            interaction_id: 交互 ID
            timeout: 超时时间（秒），默认 5 分钟

        Returns:
            用户响应结果，超时返回 None
        """
        with self._pending_lock:
            interaction = self._pending.get(interaction_id)

        if not interaction:
            return None

        if interaction.event.wait(timeout=timeout):
            result = interaction.result
            self._cleanup(interaction_id)
            return result
        else:
            self._cleanup(interaction_id)
            return None

    def set_response(self, interaction_id: str, result: Any) -> bool:
        """
        设置用户响应（由卡片回调调用）

        Args:
            interaction_id: 交互 ID
            result: 用户响应结果

        Returns:
            是否成功设置（交互是否存在）
        """
        with self._pending_lock:
            interaction = self._pending.get(interaction_id)
            if interaction:
                interaction.result = result
                interaction.event.set()
                return True
        return False

    def get_interaction(self, interaction_id: str) -> Optional[PendingInteraction]:
        """获取交互信息"""
        with self._pending_lock:
            return self._pending.get(interaction_id)

    def _cleanup(self, interaction_id: str):
        """清理已完成的交互"""
        with self._pending_lock:
            self._pending.pop(interaction_id, None)

    def cancel_all_for_chat(self, chat_id: str):
        """取消指定会话的所有待处理交互"""
        with self._pending_lock:
            to_remove = [
                iid for iid, interaction in self._pending.items()
                if interaction.chat_id == chat_id
            ]
            for iid in to_remove:
                interaction = self._pending.pop(iid, None)
                if interaction:
                    interaction.result = {"action": "cancelled"}
                    interaction.event.set()
