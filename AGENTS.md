# Quy tắc phát triển SOC GraphRAG

- Duy trì Modular Monolith. API và background worker dùng chung package Python `soc_graphrag`.
- Tách lớp API, điều phối ứng dụng, module nghiệp vụ và hạ tầng. Giữ bootstrap và configuration ở lớp nền dùng chung.
- Dùng Python đã pin và cài dependency từ `backend/uv.lock` và `frontend/package-lock.json`.
- Kiểm thử phần đã thay đổi. Báo rõ kiểm thử nào gọi dịch vụ thật, dùng mock hoặc chưa chạy.
- Đọc secret từ cấu hình môi trường. Loại `.env`, credential và dữ liệu vận hành khỏi Git.
- Giữ phạm vi milestone. Chỉ truy cập hoặc sửa mã nguồn ngoài workspace khi người dùng yêu cầu.
