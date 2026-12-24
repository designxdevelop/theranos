unless ARGV.all? { |entry| /\A-?[0-9]+\z/.match?(entry) }
  warn "expected integer cents"
  exit 2
end

puts ARGV.sum(&:to_i)
