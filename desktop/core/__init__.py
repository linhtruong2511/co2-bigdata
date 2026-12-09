"""Tầng lõi của ứng dụng Desktop: kiểm tra môi trường, sinh `deploy/.env`, quét backup, điều khiển
`docker compose`, luồng khởi tạo (restore từ backup / khởi tạo trắng) và tạo người dùng đầu tiên.

Quy ước: không import tkinter và không import package `co2` (mọi thao tác với hệ thống đi qua
`docker compose` hoặc đọc tệp); mọi lệnh ngoài đều có thể thay bằng đối tượng giả khi test.
"""
