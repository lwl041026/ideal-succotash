# 使用官方 Python 基础镜像
FROM python:3.11-slim

# 设置工作目录
WORKDIR /app

# 复制依赖文件并安装
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制项目代码
COPY server.py .
COPY index.html .
COPY manifest.json .
COPY sw.js .

# 云托管默认暴露 8080 端口
EXPOSE 8080

# 启动服务
CMD ["python", "server.py"]
