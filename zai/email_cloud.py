# -*- coding: utf-8 -*-
"""
Cloud Mail (skymail) API 客户端

对接 maillab/cloud-mail 部署的邮箱系统，接口与 TempMailClient 保持一致，
使注册流程可以直接复用。

API（已实测）：
  POST /api/login              {email, password} → data.token
  POST /api/account/add        {email} → data.accountId
  GET  /api/email/list         accountId/type/allReceive/emailId/size/timeSort
  GET  /api/email/message      emailId → 完整正文 content/text

认证：请求头 Authorization: <token>（不加 Bearer 前缀）
"""

import re
import time
import requests
from urllib.parse import urlparse, parse_qs

from . import config


class CloudMailClient:
    """Cloud Mail 邮箱 API 客户端"""

    def __init__(self, base_url=None, email=None, password=None, domain=None, proxy=None):
        self.base = (base_url or config.CLOUD_MAIL_BASE or "").rstrip("/")
        self.email = email or config.CLOUD_MAIL_EMAIL
        self.password = password or config.CLOUD_MAIL_PASSWORD
        self.domain = domain or config.CLOUD_MAIL_DOMAIN
        self.session = requests.Session()
        proxy = proxy or config.PROXY
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}
        self.session.headers.update({"User-Agent": config.UA})
        self.token = None
        self.account_id = None
        self.address = None

    def _check(self, data):
        if data.get("code") != 200:
            raise Exception(data.get("message") or f"Cloud Mail 返回错误: {data}")
        return data.get("data")

    def login(self):
        """管理员登录，获取 token。"""
        r = self.session.post(
            f"{self.base}/api/login",
            json={"email": self.email, "password": self.password},
            timeout=15,
        )
        r.raise_for_status()
        data = self._check(r.json())
        self.token = data["token"]
        self.session.headers["Authorization"] = self.token
        print(f"  [CloudMail] 登录成功: {self.email}")
        return self.token

    def create_address(self, name=None, domain=None):
        """创建邮箱地址，返回 (address, token)。"""
        if not self.token:
            self.login()
        domain = domain or self.domain
        address = f"{name}@{domain}"
        r = self.session.post(
            f"{self.base}/api/account/add",
            json={"email": address},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("code") != 200:
            raise Exception(f"创建邮箱失败: {data.get('message')} ({r.text[:200]})")
        acc = data.get("data") or {}
        self.account_id = acc.get("accountId")
        self.address = address
        print(f"  [邮箱] 创建成功: {self.address} (accountId={self.account_id})")
        return self.address, self.token

    def list_emails(self, limit=20):
        """获取当前邮箱账号的邮件摘要列表（最新在前）。"""
        params = {
            "accountId": self.account_id,
            "type": 0,
            "allReceive": 0,
            "emailId": 0,
            "size": limit,
            "timeSort": 0,
        }
        r = self.session.get(f"{self.base}/api/email/list", params=params, timeout=15)
        if r.status_code != 200:
            return []
        try:
            data = self._check(r.json())
        except Exception as e:
            print(f"  [CloudMail] 获取邮件列表失败: {e}")
            return []
        return data.get("list") or []

    def get_message(self, email_id):
        """获取单封邮件完整内容。"""
        r = self.session.get(
            f"{self.base}/api/email/message",
            params={"emailId": email_id},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        try:
            return self._check(r.json())
        except Exception as e:
            print(f"  [CloudMail] 获取邮件正文失败: {e}")
            return None

    def wait_for_email(
        self,
        sender_filter="z.ai",
        subject_filter=None,
        timeout=180,
        poll_interval=5,
        initial_wait=10,
    ):
        """轮询收件箱，等待符合条件的邮件，返回归一化 dict（含 html/text）。"""
        print(f"  [邮箱] 等待邮件（发件人含 '{sender_filter}'）...")
        print(f"  [邮箱] 先等 {initial_wait} 秒让邮件送达...")
        time.sleep(initial_wait)

        start = time.time()
        seen_ids = set()

        while time.time() - start < timeout:
            mails = self.list_emails(limit=20)
            for mail in mails:
                mail_id = mail.get("emailId")
                if mail_id in seen_ids:
                    continue
                seen_ids.add(mail_id)

                sender = mail.get("sendEmail", "") or ""
                subject = mail.get("subject", "") or ""

                if sender_filter and sender_filter.lower() not in sender.lower():
                    continue
                if subject_filter and subject_filter.lower() not in subject.lower():
                    continue

                print(f"  [邮箱] 收到邮件: {subject[:50]}")
                full = self.get_message(mail_id) or mail
                return {
                    "id": mail_id,
                    "sender": sender,
                    "subject": subject,
                    "html": full.get("content", "") or "",
                    "text": full.get("text", "") or "",
                }

            elapsed = int(time.time() - start)
            print(f"  [邮箱] 暂无新邮件（{elapsed}s/{timeout}s），{poll_interval}s 后重试...")
            time.sleep(poll_interval)

        print(f"  [邮箱] 超时 {timeout}s，未收到符合条件的邮件")
        return None
