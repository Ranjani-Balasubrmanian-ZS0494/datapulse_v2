-- RUN THIS IN YOUR SOURCE DATABASE (sh-source)
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'SourceTable')
BEGIN
    CREATE TABLE dbo.SourceTable (
        ID INT PRIMARY KEY IDENTITY(1,1),
        CustomerName NVARCHAR(100),
        Email NVARCHAR(100),
        PurchaseAmount DECIMAL(18,2),
        TransactionDate DATETIME DEFAULT GETDATE(),
        LastModifiedDate DATETIME DEFAULT GETDATE()
    );

    -- Insert some test data
    INSERT INTO dbo.SourceTable (CustomerName, Email, PurchaseAmount)
    VALUES 
    ('John Doe', 'john@example.com', 150.50),
    ('Jane Smith', 'jane@example.com', 200.00),
    ('Alice Brown', 'alice@example.com', 75.25);
END
GO

-- RUN THIS IN YOUR TARGET DATABASE (sh-target)
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'TargetTable')
BEGIN
    CREATE TABLE dbo.TargetTable (
        ID INT PRIMARY KEY,
        CustomerName NVARCHAR(100),
        Email NVARCHAR(100),
        PurchaseAmount DECIMAL(18,2),
        TransactionDate DATETIME,
        LastModifiedDate DATETIME,
        InsertedAt DATETIME DEFAULT GETDATE()
    );
END
GO

-- WATERMARK TABLE (Needed for Incremental pipeline)
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'TargetMetadataTable')
BEGIN
    CREATE TABLE dbo.TargetMetadataTable (
        TableName NVARCHAR(100),
        LastModifiedDate DATETIME
    );
    INSERT INTO dbo.TargetMetadataTable VALUES ('SourceTable', '1900-01-01');
END
GO
