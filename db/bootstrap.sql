-- Run once by an operator, as the database administrator, before the service first starts (SDD 19).
--
-- CHANGE_ME is a placeholder. Put a long random password in its place when you run this, and never
-- commit the real one. The job_scraper role owns the job_scraper database and gets no right on any
-- other database. Job Engine's own database must also have REVOKE CONNECT ... FROM PUBLIC, or every
-- login on the server can still connect to it. That is Job Engine's task.
--
-- The service creates its tables itself when it starts.

CREATE ROLE job_scraper LOGIN PASSWORD 'CHANGE_ME';
CREATE DATABASE job_scraper OWNER job_scraper;
REVOKE CONNECT ON DATABASE job_scraper FROM PUBLIC;
