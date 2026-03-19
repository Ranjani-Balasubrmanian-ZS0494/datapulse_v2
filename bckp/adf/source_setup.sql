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

    INSERT INTO dbo.SourceTable (CustomerName, Email, PurchaseAmount)
    VALUES 
    ('John Doe', 'john@example.com', 150.50),
    ('Jane Smith', 'jane@example.com', 200.00),
    ('Alice Brown', 'alice@example.com', 75.25);
END
GO
