# Образ AlmatyAir: Python 3.11 и библиотеки проекта.
# Данных и моделей внутри нет: папки data/ и artifacts/ подключаются снаружи (см. docker-compose.yml).
FROM python:3.11-slim

# libgomp1 нужен LightGBM для многопоточности (OpenMP)
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src

# config.py при старте создаёт reports/figures; создаём заранее и разрешаем запись любому пользователю,
# потому что контейнер работает не от root, а от UID хоста
RUN mkdir -p reports/figures && chmod -R a+rwX reports

# Вывод сразу в логи; домашняя папка во /tmp, чтобы библиотекам было куда писать кэш
ENV PYTHONUNBUFFERED=1 HOME=/tmp
EXPOSE 8088
CMD ["python", "-m", "uvicorn", "src.map_routing.api:app", "--host", "0.0.0.0", "--port", "8088"]