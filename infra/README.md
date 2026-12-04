# Hạ tầng phát triển

`compose.yaml` tại root quản lý Neo4j Community `5.26.34` trong Compose project `soc-graphrag-dev`. HTTP và Bolt được bind vào `127.0.0.1`. Volume `neo4j-data` giữ dữ liệu giữa các lần khởi động.

Neo4j nhận thông tin xác thực ban đầu từ `SOC_NEO4J_USERNAME` và `SOC_NEO4J_PASSWORD` trong `.env` tại root. Giữ username `neo4j` khi khởi tạo volume mới. Đổi mật khẩu trong `.env` sau khi volume đã được khởi tạo cần đồng bộ với mật khẩu thực tế của server.

Xem [hướng dẫn tại root](../README.md) để chạy và xác minh hạ tầng.
