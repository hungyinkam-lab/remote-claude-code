"""
飞书卡片构建器
"""
import json
from typing import Optional


class CardBuilder:
    """飞书卡片 JSON 构建器"""

    @staticmethod
    def build_ask_user_question_card(
        interaction_id: str,
        question: str,
        options: list[dict],
        header: str = "Claude 需要您的输入"
    ) -> str:
        """
        构建 AskUserQuestion 卡片

        Args:
            interaction_id: 交互 ID
            question: 问题内容
            options: 选项列表，每个选项是 {"label": str, "description": str}
            header: 卡片标题

        Returns:
            卡片 JSON 字符串
        """
        buttons = []
        for i, option in enumerate(options):
            label = option.get("label", str(option))
            buttons.append({
                "tag": "button",
                "text": {"tag": "plain_text", "content": label},
                "type": "primary" if i == 0 else "default",
                "value": {
                    "interaction_id": interaction_id,
                    "action": "select_option",
                    "option_index": i,
                    "option_value": label
                }
            })

        # 每行最多 3 个按钮
        action_rows = []
        for i in range(0, len(buttons), 3):
            action_rows.append({
                "tag": "action",
                "actions": buttons[i:i+3]
            })

        elements = [
            {
                "tag": "markdown",
                "content": question
            }
        ]
        elements.extend(action_rows)

        # 添加"其他"选项
        elements.append({
            "tag": "action",
            "actions": [
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "其他 (直接回复消息)"},
                    "type": "default",
                    "value": {
                        "interaction_id": interaction_id,
                        "action": "custom_input"
                    }
                }
            ]
        })

        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": header},
                "template": "blue"
            },
            "elements": elements
        }
        return json.dumps(card, ensure_ascii=False)

    @staticmethod
    def build_permission_confirm_card(
        interaction_id: str,
        tool_name: str,
        tool_input: dict,
        risk_level: str = "medium"
    ) -> str:
        """
        构建权限确认卡片

        Args:
            interaction_id: 交互 ID
            tool_name: 工具名称
            tool_input: 工具输入参数
            risk_level: 风险等级 (low/medium/high)

        Returns:
            卡片 JSON 字符串
        """
        template_color = {
            "low": "green",
            "medium": "orange",
            "high": "red"
        }.get(risk_level, "orange")

        # 格式化工具输入
        input_lines = []
        for k, v in tool_input.items():
            if k.startswith('_'):
                continue
            value_str = str(v)
            if len(value_str) > 200:
                value_str = value_str[:200] + "..."
            input_lines.append(f"**{k}**: `{value_str}`")
        input_display = "\n".join(input_lines) if input_lines else "(无参数)"

        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": "操作确认"},
                "template": template_color
            },
            "elements": [
                {
                    "tag": "markdown",
                    "content": f"Claude 想要执行以下操作：\n\n**工具**: {tool_name}\n\n{input_display}"
                },
                {"tag": "hr"},
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "允许执行"},
                            "type": "primary",
                            "value": {
                                "interaction_id": interaction_id,
                                "action": "allow",
                                "scope": "once"
                            }
                        },
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "拒绝"},
                            "type": "danger",
                            "value": {
                                "interaction_id": interaction_id,
                                "action": "deny"
                            }
                        },
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "允许本次会话"},
                            "type": "default",
                            "value": {
                                "interaction_id": interaction_id,
                                "action": "allow",
                                "scope": "session"
                            }
                        }
                    ]
                }
            ]
        }
        return json.dumps(card, ensure_ascii=False)

    @staticmethod
    def build_plan_approval_card(
        interaction_id: str,
        plan_title: str,
        plan_content: str
    ) -> str:
        """
        构建计划审批卡片

        Args:
            interaction_id: 交互 ID
            plan_title: 计划标题
            plan_content: 计划内容 (markdown)

        Returns:
            卡片 JSON 字符串
        """
        # 限制内容长度
        if len(plan_content) > 2000:
            plan_content = plan_content[:2000] + "\n\n... (内容过长已截断)"

        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": f"执行计划: {plan_title}"},
                "template": "purple"
            },
            "elements": [
                {
                    "tag": "markdown",
                    "content": plan_content
                },
                {"tag": "hr"},
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "批准执行"},
                            "type": "primary",
                            "value": {
                                "interaction_id": interaction_id,
                                "action": "approve"
                            }
                        },
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "修改计划"},
                            "type": "default",
                            "value": {
                                "interaction_id": interaction_id,
                                "action": "modify"
                            }
                        },
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "取消"},
                            "type": "danger",
                            "value": {
                                "interaction_id": interaction_id,
                                "action": "cancel"
                            }
                        }
                    ]
                }
            ]
        }
        return json.dumps(card, ensure_ascii=False)

    @staticmethod
    def build_status_card(
        title: str,
        content: str,
        status: str = "info"
    ) -> str:
        """
        构建状态提示卡片

        Args:
            title: 标题
            content: 内容
            status: 状态 (info/success/warning/error)

        Returns:
            卡片 JSON 字符串
        """
        template_color = {
            "info": "blue",
            "success": "green",
            "warning": "orange",
            "error": "red"
        }.get(status, "blue")

        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": template_color
            },
            "elements": [
                {
                    "tag": "markdown",
                    "content": content
                }
            ]
        }
        return json.dumps(card, ensure_ascii=False)
