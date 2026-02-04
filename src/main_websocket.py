"""
飞书长连接方式接收消息 - 支持卡片交互

使用官方 SDK 的 WebSocket 长连接，无需公网域名
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import os
from dotenv import load_dotenv
load_dotenv()

import json
import logging
import threading
from queue import Queue

import lark_oapi as lark
from lark_oapi.adapter.flask import *
from lark_oapi.api.im.v1 import *

from src.claude_code.interactive_conversation import chat_with_interaction_sync
from src.feishu_utils.feishu_utils import send_message, reply_message, reply_message_with_at
from src.feishu_utils.interaction import InteractionManager
from src.data_base_utils import get_session, save_session

APP_ID = os.getenv("APP_ID")
APP_SECRET = os.getenv("APP_SECRET")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 机器人的 open_id（启动时获取）
BOT_OPEN_ID = None


def get_bot_open_id():
    """获取机器人的 open_id"""
    global BOT_OPEN_ID
    if BOT_OPEN_ID:
        return BOT_OPEN_ID

    from src.feishu_utils.feishu_utils import get_tenant_access_token, get_headers
    import requests

    token = get_tenant_access_token()
    res = requests.get(
        'https://open.feishu.cn/open-apis/bot/v3/info',
        headers=get_headers(token)
    ).json()

    if res.get('code') == 0:
        BOT_OPEN_ID = res['bot']['open_id']
        logger.info(f"机器人 open_id: {BOT_OPEN_ID}")
    return BOT_OPEN_ID

# 正在处理中的 chat_id 队列
_active_queues: dict[str, Queue] = {}
_queue_lock = threading.Lock()

# 交互管理器
interaction_manager = InteractionManager()


def handle_card_action(data) -> dict:
    """
    处理卡片按钮点击回调

    Args:
        data: P2CardActionTrigger 事件数据

    Returns:
        响应字典，包含 toast 提示
    """
    try:
        # 解析回调数据
        event = data.event
        action = event.action
        value = action.value if action else {}

        if isinstance(value, str):
            value = json.loads(value)

        interaction_id = value.get('interaction_id')
        action_type = value.get('action')

        logger.info(f"卡片回调: interaction_id={interaction_id}, action={action_type}")

        if not interaction_id:
            return {"toast": {"type": "error", "content": "无效的交互"}}

        # 根据不同的 action 处理
        if action_type == 'select_option':
            # AskUserQuestion 选项选择
            option_value = value.get('option_value')
            interaction_manager.set_response(interaction_id, option_value)
            return {"toast": {"type": "success", "content": f"已选择: {option_value}"}}

        elif action_type == 'custom_input':
            # 自定义输入 - 提示用户直接发消息
            return {"toast": {"type": "info", "content": "请直接发送您的输入内容"}}

        elif action_type == 'allow':
            # 权限确认 - 允许
            scope = value.get('scope', 'once')
            interaction_manager.set_response(interaction_id, {'action': 'allow', 'scope': scope})
            msg = "操作已授权" if scope == "once" else "已授权本次会话"
            return {"toast": {"type": "success", "content": msg}}

        elif action_type == 'deny':
            # 权限确认 - 拒绝
            interaction_manager.set_response(interaction_id, {'action': 'deny'})
            return {"toast": {"type": "warning", "content": "操作已拒绝"}}

        elif action_type == 'approve':
            # Plan 审批 - 批准
            interaction_manager.set_response(interaction_id, {'action': 'approve'})
            return {"toast": {"type": "success", "content": "计划已批准，开始执行"}}

        elif action_type == 'modify':
            # Plan 审批 - 修改
            interaction_manager.set_response(interaction_id, {'action': 'modify'})
            return {"toast": {"type": "info", "content": "请发送修改意见"}}

        elif action_type == 'cancel':
            # Plan 审批 - 取消
            interaction_manager.set_response(interaction_id, {'action': 'cancel'})
            return {"toast": {"type": "warning", "content": "计划已取消"}}

        return {}

    except Exception as e:
        logger.error(f"处理卡片回调失败: {e}", exc_info=True)
        return {"toast": {"type": "error", "content": f"处理失败: {str(e)}"}}


def chat_with_claude(chat_id: str, message: str) -> str:
    """
    调用 Claude Code（使用交互式客户端）
    """
    session_id = get_session(chat_id)

    # 使用交互式客户端
    reply, new_session_id = chat_with_interaction_sync(
        chat_id=chat_id,
        message=message,
        session_id=session_id
    )

    if new_session_id != session_id:
        save_session(chat_id, new_session_id)
        logger.info(f"会话映射: {chat_id[:8]}... -> {new_session_id[:8]}...")

    return reply


def _process_chat_queue(chat_id: str, message_id: str, chat_type: str, sender_id: str, queue: Queue):
    """
    处理指定 chat_id 的消息队列（FIFO）

    Args:
        chat_id: 会话 ID
        message_id: 消息 ID
        chat_type: 消息类型 (group/p2p)
        sender_id: 发送人 open_id
        queue: 消息队列
    """
    while True:
        with _queue_lock:
            if queue.empty():
                _active_queues.pop(chat_id, None)
                return
            text = queue.get_nowait()

        try:
            reply = chat_with_claude(chat_id, text)

            # 群聊中 @发送人
            if chat_type == "group" and sender_id:
                reply_message_with_at(message_id, reply, sender_id)
            elif chat_type == "group":
                reply_message(message_id, reply)
            else:
                send_message(chat_id, reply)
            logger.info(f"回复: {reply[:100]}...")
        except Exception as e:
            logger.error(f"处理失败 [{chat_id[:8]}...]: {e}", exc_info=True)
            # 发送错误消息
            try:
                error_msg = f"处理失败: {str(e)}"
                if chat_type == "group":
                    reply_message(message_id, error_msg)
                else:
                    send_message(chat_id, error_msg)
            except Exception:
                pass


def enqueue_message(chat_id: str, message_id: str, text: str, chat_type: str, sender_id: str = None):
    """将消息加入队列"""
    with _queue_lock:
        if chat_id in _active_queues:
            _active_queues[chat_id].put(text)
        else:
            queue = Queue()
            queue.put(text)
            _active_queues[chat_id] = queue
            threading.Thread(
                target=_process_chat_queue,
                args=(chat_id, message_id, chat_type, sender_id, queue),
                daemon=True
            ).start()


def handle_message(data: lark.im.v1.P2ImMessageReceiveV1) -> None:
    """处理接收到的消息"""
    try:
        event = data.event
        message = event.message
        message_id = message.message_id

        logger.info(f"收到原始消息: chat_type={message.chat_type}, mentions={message.mentions}")

        # 群聊中只有机器人被 @ 才回复
        if message.chat_type == "group":
            if not message.mentions:
                logger.info(f"消息无 mentions，忽略: {message_id}")
                return

            # 检查机器人是否在 mentions 列表中
            bot_open_id = get_bot_open_id()
            bot_mentioned = False
            for mention in message.mentions:
                # 尝试多种方式获取 mention id
                mention_id = None
                if hasattr(mention, 'id') and mention.id:
                    if hasattr(mention.id, 'open_id'):
                        mention_id = mention.id.open_id
                    elif hasattr(mention.id, 'user_id'):
                        mention_id = mention.id.user_id
                logger.info(f"检查 mention: name={mention.name}, id={mention_id}, bot_id={bot_open_id}")
                if mention_id == bot_open_id:
                    bot_mentioned = True
                    break

            if not bot_mentioned:
                logger.info(f"消息未 @ 机器人，忽略: {message_id}")
                return

        # 获取发送人 ID
        sender = event.sender
        sender_id = sender.sender_id.open_id if sender and sender.sender_id else None

        # 解析消息内容
        content = json.loads(message.content)
        text = content.get("text", "")

        # 去掉 @机器人
        if message.mentions:
            for mention in message.mentions:
                text = text.replace(f"@{mention.name}", "").strip()

        if not text:
            return

        chat_id = message.chat_id
        logger.info(f"收到消息: {message_id}: {text} (from: {sender_id})")

        # 加入队列，按 chat_id 串行处理
        enqueue_message(chat_id, message_id, text, message.chat_type, sender_id)

    except Exception as e:
        logger.error(f"处理消息失败: {e}", exc_info=True)


def main():
    # 创建事件处理器
    event_handler_builder = lark.EventDispatcherHandler.builder("", "")

    # 注册消息接收处理
    event_handler_builder.register_p2_im_message_receive_v1(handle_message)

    # 尝试注册卡片回调处理
    try:
        event_handler_builder.register_p2_card_action_trigger(handle_card_action)
        logger.info("已注册卡片回调处理器")
    except AttributeError:
        logger.warning("当前 SDK 版本不支持 register_p2_card_action_trigger，卡片交互功能受限")

    # 创建客户端
    client = lark.ws.Client(
        APP_ID,
        APP_SECRET,
        event_handler=event_handler_builder.build(),
        log_level=lark.LogLevel.INFO,
    )

    logger.info("启动飞书长连接（支持卡片交互）...")
    client.start()


if __name__ == "__main__":
    main()
