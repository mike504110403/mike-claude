package x

func up(tx *gorm.DB) error {
	return tx.Exec("ALTER TABLE game_config MODIFY COLUMN is_x TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否啟用'").Error
}
