\getenv reader_password RAG_READER_PASSWORD
\if :{?reader_password}
ALTER ROLE stocksense_rag_reader LOGIN PASSWORD :'reader_password';
\endif
