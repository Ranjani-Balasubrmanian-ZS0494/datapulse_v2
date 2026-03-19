-- RUN THIS IN YOUR TARGET DATABASE (sh-target)
CREATE OR ALTER PROCEDURE dbo.sp_ArchiveOldRecords
    @RetentionDays INT = 30
AS
BEGIN
    SET NOCOUNT ON;
    
    -- In a real scenario, you'd move records to a history table.
    -- For this demo, we'll just log how many records *would* be archived.
    DECLARE @CutoffDate DATETIME = DATEADD(day, -@RetentionDays, GETDATE());
    
    PRINT 'Archiving records older than ' + CAST(@CutoffDate AS NVARCHAR(30));
    
    -- Example delete (commented out for safety)
    -- DELETE FROM dbo.TargetTable WHERE TransactionDate < @CutoffDate;
    
    SELECT COUNT(*) as RecordsToArchive FROM dbo.TargetTable WHERE TransactionDate < @CutoffDate;
END
GO
