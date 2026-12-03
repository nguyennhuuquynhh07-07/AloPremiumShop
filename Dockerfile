FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1

# Cài đặt các gói phụ thuộc
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Sao chép mã nguồn
COPY . .

# Khai báo port web server mặc định (Render truyền $PORT) và mount point cho Persistent Disk
EXPOSE 8080
VOLUME ["/var/data"]

# Chạy bot Telegram + HTTP Server
CMD ["python", "-u", "bot.py"]
