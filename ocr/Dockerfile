# PaddleOCR CPU 推理容器（发票图片/扫描件兜底识别）
# 基础镜像为百度官方 PaddlePaddle CPU 版，用百度容器仓库（国内可达，不走 Docker Hub）。
# 境外部署可改回 Docker Hub：FROM paddlepaddle/paddle:3.0.0
# 标签列表见 https://hub.docker.com/r/paddlepaddle/paddle/tags 或飞桨官网安装文档
FROM ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddle:3.0.0

ENV PYTHONUNBUFFERED=1 \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

# paddleocr 与 paddlex 必须锁成配套版本（不锁会被 pip 拉成不兼容的新 paddlex，启动报
# "PaddlePredictorOption.__init__() takes 1 positional argument but 2 were given"）
RUN pip install --no-cache-dir "paddleocr==3.0.0" "paddlex==3.0.0" "fastapi>=0.110" "uvicorn[standard]>=0.29" "python-multipart>=0.0.9"

WORKDIR /srv
COPY ocr_server.py .

EXPOSE 8080
CMD ["uvicorn", "ocr_server:app", "--host", "0.0.0.0", "--port", "8080"]
