# Flashcard AI Backend

## Cài đặt Windows

Từ thư mục `Backend`:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Điền `.env` bằng thông tin MySQL đã tạo theo README cấp dự án. File thật bị Git ignore.

## Database và migration

```powershell
python manage.py makemigrations --check --dry-run
python manage.py migrate --plan
python manage.py migrate
python manage.py showmigrations
```

Không chạy `makemigrations` trên production. Luôn backup MySQL trước migration có thay đổi/xóa dữ liệu.

## Chạy local

```powershell
python manage.py runserver
```

API mặc định tại `http://127.0.0.1:8000/api/`; health AI tại `/api/ai/health/`.

## AI provider

Các giá trị chính trong `.env`:

- `AI_PROVIDER=ollama`: chỉ gọi Ollama.
- `AI_PROVIDER=failover`: thử các provider trong thứ tự cấu hình cho từng task.
- `AI_PROVIDER=hybrid`: tên tương thích cũ, hiện hoạt động local-only qua Ollama và không có remote fallback.
- `OLLAMA_MODEL_TIER=fast|quality`: chọn `qwen3.5:4b` hoặc `qwen3.5:9b`.
- `LEARN_AI_READING_DISTRACTORS_ENABLED=true`: dùng Ollama tạo đáp án nhiễu Hiragana gần giống cho câu “chọn Hiragana đúng”. Khi tạo một phiên có dạng này, hệ thống sẽ làm nóng và lưu đáp án nhiễu cho toàn bộ thẻ được chọn trước khi mở màn hình học; các lần sau tái sử dụng cache.

Tải model thủ công; model không thuộc repository:

```powershell
ollama pull qwen3.5:4b
ollama pull qwen3.5:9b
ollama serve
```

Có thể kiểm tra Ollama integration khi service/model đã sẵn sàng:

```powershell
$env:RUN_OLLAMA_TESTS="1"
python manage.py test api.tests_ollama_integration --settings=backend_NQN.settings_test
Remove-Item Env:RUN_OLLAMA_TESTS
```

## Test và kiểm tra

```powershell
python manage.py check --settings=backend_NQN.settings_test
python manage.py test --settings=backend_NQN.settings_test
python manage.py makemigrations --check --dry-run --settings=backend_NQN.settings_test
```

Ollama integration tests được skip mặc định để CI không tải model hoặc gọi dịch vụ bên ngoài.

## Queued Xkiro worker

Queued Xkiro requests are stored as FIFO jobs in the database and return
immediately to the browser with a queue position. Apply migrations, then run
exactly one worker process:

```powershell
python manage.py migrate
python manage.py process_local_ai_jobs
```

The worker processes one Xkiro job at a time, in creation order. Keep this
command running alongside the web server (for example as a Windows service or
separate process in deployment). Run the distractor worker separately so new
decks can precompute test choices:

```powershell
python manage.py process_distractor_jobs
```

## Production

Sao chép `.env.production.example` thành `.env`, thay toàn bộ placeholder và đặt settings module trước khi chạy:

```powershell
$env:DJANGO_SETTINGS_MODULE="backend_NQN.settings_production"
python manage.py check --deploy
python manage.py migrate --plan
python manage.py migrate
python manage.py collectstatic --noinput
waitress-serve --listen=127.0.0.1:8000 backend_NQN.wsgi:application
```

Đặt Waitress sau reverse proxy HTTPS. Không dùng `runserver` cho production. Hoàn thành [production checklist](../docs/PRODUCTION_CHECKLIST.md) trước khi mở traffic.
