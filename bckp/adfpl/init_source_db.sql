-- ============================================================
-- init_source_db.sql
-- Run this ONCE in the Source SQL Database (SourceDB)
-- after deployment via Azure Portal Query Editor.
--
-- Creates: dbo.StudentMarks
-- Columns: StudentId, StudentName, Language1, Language2,
--          Maths, Science, SocialScience
-- ============================================================

-- Create the source table
IF NOT EXISTS (
    SELECT 1 FROM sys.tables t
    JOIN sys.schemas s ON t.schema_id = s.schema_id
    WHERE s.name = 'dbo' AND t.name = 'StudentMarks'
)
BEGIN
    CREATE TABLE dbo.StudentMarks (
        StudentId     INT            NOT NULL,
        StudentName   NVARCHAR(200)  NOT NULL,
        Language1     DECIMAL(6,2)   NOT NULL,
        Language2     DECIMAL(6,2)   NOT NULL,
        Maths         DECIMAL(6,2)   NOT NULL,
        Science       DECIMAL(6,2)   NOT NULL,
        SocialScience DECIMAL(6,2)   NOT NULL,
        RecordedAt    DATETIME2      NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT PK_StudentMarks PRIMARY KEY (StudentId)
    );
    PRINT 'Table dbo.StudentMarks created.';
END
ELSE
BEGIN
    PRINT 'Table dbo.StudentMarks already exists.';
END

-- Insert sample student records
-- (uses MERGE so re-running this script is safe)
MERGE dbo.StudentMarks AS target
USING (VALUES
    (1,  'Alice Johnson',   85.00,  78.00,  92.00,  81.00,  74.00),
    (2,  'Bob Smith',       72.00,  68.00,  85.00,  90.00,  88.00),
    (3,  'Carol Williams',  91.00,  88.00,  95.00,  72.00,  80.00),
    (4,  'David Brown',     65.00,  70.00,  78.00,  84.00,  76.00),
    (5,  'Emma Davis',      88.00,  82.00,  90.00,  96.00,  92.00),
    (6,  'Frank Wilson',    74.00,  76.00,  68.00,  60.00,  65.00),
    (7,  'Grace Moore',     93.00,  90.00,  87.00,  78.00,  85.00),
    (8,  'Henry Taylor',    55.00,  60.00,  72.00,  66.00,  70.00),
    (9,  'Iris Anderson',   80.00,  75.00,  88.00,  82.00,  79.00),
    (10, 'Jack Thomas',     77.00,  72.00,  65.00,  90.00,  83.00)
) AS source (StudentId, StudentName, Language1, Language2, Maths, Science, SocialScience)
ON target.StudentId = source.StudentId
WHEN NOT MATCHED THEN
    INSERT (StudentId, StudentName, Language1, Language2, Maths, Science, SocialScience)
    VALUES (source.StudentId, source.StudentName, source.Language1, source.Language2,
            source.Maths, source.Science, source.SocialScience);

PRINT 'Sample data inserted. Row count:';
SELECT COUNT(*) AS TotalRows FROM dbo.StudentMarks;

-- Preview the data
SELECT * FROM dbo.StudentMarks ORDER BY StudentId;
