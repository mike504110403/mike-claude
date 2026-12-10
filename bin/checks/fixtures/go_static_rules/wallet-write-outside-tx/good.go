package x

func (m *R) apply(db *gorm.DB) error {
	tx := db.Begin()
	if err := m.InsertWalletRecordSkipNonPositiveTx(tx, rec); err != nil {
		tx.Rollback()
		return err
	}
	return tx.Commit().Error
}
