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

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'TargetMetadataTable')
BEGIN
    CREATE TABLE dbo.TargetMetadataTable (
        TableName NVARCHAR(100),
        LastModifiedDate DATETIME
    );
    INSERT INTO dbo.TargetMetadataTable VALUES ('SourceTable', '1900-01-01');
END
GO
