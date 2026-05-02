import requests
import ssl
from slack_sdk import WebClient
from slack_sdk.models.blocks import (
    SectionBlock,
    DividerBlock,
    HeaderBlock,
    ContextBlock,
    MarkdownTextObject
)

from src.core.logger import logger


class SlackHelper(object):
    def __init__(self, slack_config) -> None:
        self.slack_bot_token = slack_config.get('slack_bot_token','')
        self.slack_post_url = slack_config.get('slack_post_url','')
        # 禁用 SSL 验证
        ssl_context = ssl.create_default_context()
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
        self.web_client = WebClient(self.slack_bot_token, ssl=ssl_context)

    def send_direct_message(self, user_id, content):
        """发送私信给单个用户（复用已有对话）"""
        try:
            # 获取与用户的现有对话 ID
            conversation_id = self._get_user_conversation_id(user_id)
            logger.info(f'正在发送私信给用户: {user_id}')
            self.send_message(conversation_id or user_id, content)
            logger.info(f'私信发送成功: {user_id}')
        except Exception as e:
            logger.error(f'私信发送失败: {user_id}, 错误: {str(e)}')

    def _get_user_conversation_id(self, user_id):
        """获取与用户的现有对话 ID"""
        try:
            response = self.web_client.conversations_list(
                types="im",
                user=user_id
            )
            if response["ok"] and response["channels"]:
                return response["channels"][0]["id"]
        except Exception as e:
            logger.error(f"获取对话 ID 失败: {str(e)}")
        return None
    def send_messages_with_color_bar(self, channel_id, messages):
        try:
            blocks = [{'type': 'section', 'text': {'type': 'mrkdwn', 'text': item['text']}} for item in messages]
            attachments = [{'color': messages[i]['color'], 'blocks': [blocks[i]]} for i in range(len(messages))]
            body = {
                'channel': channel_id,
                'attachments': attachments
            }

            response = requests.post(self.slack_post_url,
                                     json=body,
                                     headers={'Authorization': f'Bearer {self.slack_bot_token}'}
                                     ).json()

            if response['ok']:
                logger.info(f'channelid: {channel_id} content: {body} 发送成功!')
            else:
                logger.error(f'channelid: {channel_id} content: {body} 发送失败!')
        except Exception as e:
            logger.error(f'channelid: {channel_id} 发送失败!')

    def send_message_channels_with_color_bar(self, channel_list, content, color):
        for channel_id in channel_list:
            try:
                logger.info('发送信息: ' + channel_id)
                self.send_message_with_color_bar(channel_id, content, color)
                logger.info('发送成功: ' + channel_id)
            except Exception:
                logger.error('发送失败: 请检查 channel_id 是否设置正确')

    def send_message_with_color_bar(self, channel_id, content, color):
        try:
            response = requests.post(self.slack_post_url, json={
                'channel': channel_id,
                'attachments': [{
                    'color': color,
                    'text': content
                }]
            }, headers={'Authorization': f'Bearer {self.slack_bot_token}'}).json()

            if response['ok']:
                logger.info(f'content: {content} 发送成功!')
            else:
                logger.error(f'content: {content} 发送失败!')
        except Exception:
            logger.error(f'content: {content} 发送失败!')

    def send_message(self, channel_id, content):
        try:
            response = requests.post(self.slack_post_url, {
                'token': self.slack_bot_token,
                'channel': channel_id,
                'text': content,
            }).json()

            if response['ok']:
                logger.info(f'content: {content} 发送成功!')
            else:
                logger.error(f'content: {content} 发送失败!')
        except Exception as e:
            logger.error(f'content: {content} 发送失败!')


    def send_message_channels(self, channel_list, content):
        for channel_id in channel_list:
            try:
                logger.info('发送信息: ' + channel_id)
                self.send_message(channel_id, content)
                logger.error('发送成功: ' + channel_id)
            except Exception:
                logger.error('发送失败: 请检查 channel_id 是否设置正确')

    def only_upload_files(self, file_list, desc):
        ssl._create_default_https_context = ssl._create_unverified_context
        message = desc
        try:
            logger.info(f'开始上传文件.... {file_list}')
            for file in file_list:
                upload = self.web_client.files_upload(file=file, filename=file)
                logger.info(upload)
                message = message + "<" + upload['file']['permalink'] + "| >"
            logger.info(f'上传文件成功.... {file_list}')
        except Exception as e:
            logger.error(f'上传文件失败 {file_list}')
        return message

    def upload_files(self, channel_list, file_list, desc):
        ssl._create_default_https_context = ssl._create_unverified_context
        if len(channel_list) == 0:
            logger.error('未指定 channel_id')
            return

        message = self.only_upload_files(file_list, desc)
        self.send_message_channels(channel_list, message)

    def upload_files_with_color_bar(self, channel_list, file_list, desc, color):
        ssl._create_default_https_context = ssl._create_unverified_context
        if len(channel_list) == 0:
            logger.error('未指定 channel_id')
            return

        message = self.only_upload_files(file_list, desc)
        self.send_message_channels_with_color_bar(channel_list, message, color)
        self.upload_files(channel_list, file_list, "")

    def build_message(self, content, color):
        return {'text': content, 'color': color}

    def send_message_link_format(self, channel_id, content):
        try:
            """
            发送不带链接样式消息-单个channel_id
            """
            ssl._create_default_https_context = ssl._create_unverified_context
            section_block = SectionBlock(text=MarkdownTextObject(text=content, verbatim=True))
            message = {
                "blocks": [
                    section_block.to_dict()
                ]
            }
            # 发送消息
            response = self.web_client.chat_postMessage(channel=channel_id, blocks=message["blocks"])
            if response['ok']:
                logger.info(f'content: {content} 发送成功!')
            else:
                logger.error(f'content: {content} 发送失败!')
        except Exception as e:
            print(e)


    def send_message_links_format(self, channel_list, content):
        """
        发送不带链接样式消息-多个channel_list
        """
        for channel_id in channel_list:
            try:
                logger.info('发送信息: ' + channel_id)
                self.send_message_link_format(channel_id, content)
                logger.info('发送成功: ' + channel_id)
            except Exception:
                logger.error('发送失败: 请检查 channel_id 是否设置正确')

    def send_fancy_notification(self, channel_id, title, content, subtitle=None, footer_text=None, footer_icon=None):
        """
        发送美观的 Slack 通知
        :param channel_id: 频道 ID
        :param title: 通知标题
        :param content: 通知主要内容
        :param subtitle: 副标题（可选）
        :param footer_text: 底部文本（可选）
        :param footer_icon: 底部图标 URL（可选）
        """
        blocks = [
            HeaderBlock(
                text=title
            ),
            DividerBlock()
        ]

        if subtitle:
            blocks.append(
                SectionBlock(
                    text=MarkdownTextObject(text=f"*{subtitle}*")
                )
            )

        blocks.append(
            SectionBlock(
                text=MarkdownTextObject(text=content)
            )
        )

        if footer_text or footer_icon:
            footer_elements = []
            if footer_icon:
                footer_elements.append(footer_icon)
            if footer_text:
                footer_elements.append(footer_text)
            blocks.append(
                ContextBlock(
                    elements=[MarkdownTextObject(text=" ".join(footer_elements))]
                )
            )

        try:
            response = self.web_client.chat_postMessage(
                channel=channel_id,
                text=f"{title}\n{content}",  # 新增text参数
                blocks=[block.to_dict() for block in blocks]
            )
            if response['ok']:
                logger.info('通知发送成功到频道 {0}'.format(channel_id))
            else:
                logger.error('通知发送失败到频道 {0}, 错误信息: {1}'.format(channel_id, response.get("error")))
        except Exception as e:
            logger.error('通知发送失败到频道 {0}, 异常信息: {1}'.format(channel_id, str(e)))